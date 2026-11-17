"""
custos.py — Fase de teste do celular dos pais: o projeto paga, com teto por crianca por mes e um
disjuntor diario para a rede inteira (decisao do Daniel, 27/10/2026: R$ 5 por crianca).

Desde 05/11/2026 ha tambem um orcamento mensal da rede (TETO_REDE_MES). Ele nunca e ultrapassado por
construcao: o teto de cada crianca e o menor entre TETO_CRIANCA_MES e o orcamento dividido pelas
criancas que tem celular cadastrado, e a soma da rede tambem e conferida a cada ligacao.

O custo e estimado a partir de call_logs (duracao arredondada para cima ao minuto) com as tarifas em
cfg. A fatura real e da operadora; as tarifas aqui sao conservadoras. Quando a crianca chega ao teto,
9/8+ID e a entrada pelo celular param ate o mes virar, com mensagem no telefone. Avisos por e-mail
para ALERTA_EMAIL ao passar de ALERTA_FRACAO e ao esgotar.
"""

import math

import calendar

from sqlalchemy import select, insert, text, func, and_

from .. import ids, db, auditoria
from ..tempo import agora, em_sp

SEGUNDOS_MINIMOS = 60   # abaixo disso, nem comeca a ligacao


def _saida(row):
    """Ligacao da crianca para fora: 9/8+ID (celular de casa) ou numero de 10/11 digitos (telefone da lista, doc 20)."""
    c = row['callee_ext'] or ''
    if c[:1] in ('9', '8') and ids.e_id(c[1:]):   # 9/8 + ID de 6 digitos ou legado (doc 21)
        return True
    return c.isdigit() and len(c) in (10, 11) and not _entrada(row)


def _entrada(row):
    return row['caller_ext'].isdigit() and len(row['caller_ext']) in (10, 11)


def custo_chamada(row, cfg, so_pago=False):
    """Custo estimado da ligacao. Com so_pago=True, as pernas que sairam pela Vono (minutos ilimitados, B30)
    valem zero: e o que a rede paga de fato. Sem, toda ligacao com celular vale a tarifa: e a medida em
    'reais-equivalentes' usada no teto por crianca, que e um limite de minutos, nao de dinheiro."""
    if row['status'] != 'ALLOWED' or not row['duration_seconds']:
        return 0.0
    if so_pago and row.get('tronco') == 'vono':
        return 0.0
    minutos = math.ceil(row['duration_seconds'] / 60)
    if _saida(row):
        return minutos * cfg.TARIFA_SAIDA_MIN
    if _entrada(row):
        return minutos * cfg.TARIFA_ENTRADA_MIN
    return 0.0


def _rows(conn, cond, params):
    return conn.execute(text("SELECT caller_ext, callee_ext, status, duration_seconds, tronco FROM call_logs WHERE " + cond), params).mappings().all()


def gasto_crianca_mes(conn, id_rede, cfg, ref=None):
    mes = em_sp(ref or agora()).strftime('%Y-%m')
    rows = _rows(conn, "(caller_ext = :e OR callee_ext = :e OR callee_ext = :n OR callee_ext = :o) AND timestamp LIKE :m",
                 {'e': id_rede, 'n': '9' + id_rede, 'o': '8' + id_rede, 'm': mes + '%'})
    return round(sum(custo_chamada(r, cfg) for r in rows if _saida(r) or _entrada(r)), 2)


def uso_crianca_mes(conn, id_rede, cfg, ref=None):
    """Para a pagina Celulares, em minutos e sem dinheiro: quanto a crianca ja falou com celular no mes
    (cada ligacao arredondada para cima) e por quantos minutos ainda pode ligar para o celular."""
    mes = em_sp(ref or agora()).strftime('%Y-%m')
    rows = _rows(conn, "(caller_ext = :e OR callee_ext = :e OR callee_ext = :n OR callee_ext = :o) AND timestamp LIKE :m",
                 {'e': id_rede, 'n': '9' + id_rede, 'o': '8' + id_rede, 'm': mes + '%'})
    usados = sum(math.ceil(r['duration_seconds'] / 60) for r in rows
                 if (_saida(r) or _entrada(r)) and r['status'] == 'ALLOWED' and r['duration_seconds'])
    return {'usados': usados, 'restam': segundos_permitidos(conn, cfg, id_rede, 'saida', ref) // 60}


def franquia_minutos(conn, cfg):
    """Estimativa folgada do limite mensal por crianca, em minutos, para mostrar aos pais: quanto da para a
    crianca ligar para o celular e quanto da para o celular ligar para ela (arredondado para baixo, de 5 em 5
    e de 10 em 10). None se nao ha limite."""
    teto = teto_crianca(conn, cfg)
    if teto <= 0 or cfg.TARIFA_SAIDA_MIN <= 0 or cfg.TARIFA_ENTRADA_MIN <= 0:
        return None
    saida, entrada = teto / cfg.TARIFA_SAIDA_MIN, teto / cfg.TARIFA_ENTRADA_MIN
    return {'saida': int(saida // 5 * 5) if saida >= 10 else int(saida),
            'entrada': int(entrada // 10 * 10) if entrada >= 20 else int(entrada)}


def gasto_rede_dia(conn, cfg, ref=None):
    dia = em_sp(ref or agora()).strftime('%Y-%m-%d')
    rows = _rows(conn, "timestamp LIKE :d", {'d': dia + '%'})
    return round(sum(custo_chamada(r, cfg, so_pago=True) for r in rows), 2)


def gasto_rede_mes(conn, cfg, ref=None):
    mes = em_sp(ref or agora()).strftime('%Y-%m')
    rows = _rows(conn, "timestamp LIKE :m", {'m': mes + '%'})
    return round(sum(custo_chamada(r, cfg, so_pago=True) for r in rows), 2)


def teto_vono_minutos(cfg):
    """Minutos da Vono que a rede usa por mes antes de desviar para a Nvoip (0 = sem Vono)."""
    return int(cfg.VONO_FRACAO * cfg.VONO_CANAIS * cfg.VONO_MIN_CANAL_MES) if cfg.VONO_CANAIS > 0 else 0


def minutos_vono_mes(conn, ref=None):
    mes = em_sp(ref or agora()).strftime('%Y-%m')
    rows = _rows(conn, "timestamp LIKE :m AND tronco = 'vono'", {'m': mes + '%'})
    return sum(math.ceil(r['duration_seconds'] / 60) for r in rows if r['status'] == 'ALLOWED' and r['duration_seconds'])


def vono_disponivel(conn, cfg, ref=None):
    """A proxima ligacao pode sair pela Vono? Nao se nao ha Vono ou se o mes ja encostou no teto de minutos."""
    teto = teto_vono_minutos(cfg)
    return teto > 0 and minutos_vono_mes(conn, ref) < teto


def criancas_com_celular(conn):
    """Criancas ativas de familias com pelo menos um celular cadastrado: sao as que podem gastar."""
    com_celular = select(db.familia_telefones.c.familia_id).where(db.familia_telefones.c.ativo.is_(True))
    return conn.execute(select(func.count()).select_from(db.criancas)
                        .where(and_(db.criancas.c.ativa.is_(True), db.criancas.c.familia_id.in_(com_celular)))).scalar() or 0


def teto_crianca(conn, cfg):
    """Teto efetivo por crianca no mes, em R$ (0 = sem teto). E o menor entre TETO_CRIANCA_MES e a parte
    de cada crianca no orcamento da rede, arredondada para baixo: assim a soma nunca passa do orcamento."""
    tetos = []
    if cfg.TETO_CRIANCA_MES > 0:
        tetos.append(cfg.TETO_CRIANCA_MES)
    # Sem Vono, o orcamento da rede e dividido entre as criancas; com Vono os minutos nao custam por
    # ligacao, e a divisao bloquearia a toa (o orcamento segue protegido pelos tetos da rede, so Nvoip).
    if cfg.TETO_REDE_MES > 0 and cfg.VONO_CANAIS == 0:
        n = criancas_com_celular(conn)
        if n:
            tetos.append(math.floor(cfg.TETO_REDE_MES / n * 100) / 100)
    return min(tetos) if tetos else 0.0


def segundos_permitidos(conn, cfg, id_rede, sentido='saida', ref=None):
    """Quanto tempo a ligacao pode durar sem furar os tetos. 0 = nao pode comecar."""
    tarifa = cfg.TARIFA_SAIDA_MIN if sentido == 'saida' else cfg.TARIFA_ENTRADA_MIN
    if tarifa <= 0:
        return 24 * 3600
    limites = []
    teto = teto_crianca(conn, cfg)
    if teto > 0:
        limites.append(teto - gasto_crianca_mes(conn, id_rede, cfg, ref))
    if cfg.TETO_REDE_MES > 0:
        limites.append(cfg.TETO_REDE_MES - gasto_rede_mes(conn, cfg, ref))
    if cfg.TETO_REDE_DIA > 0:
        limites.append(cfg.TETO_REDE_DIA - gasto_rede_dia(conn, cfg, ref))
    if not limites:
        return 24 * 3600
    restante = min(limites)
    segundos = int(round(restante / tarifa * 60))
    return segundos if segundos >= SEGUNDOS_MINIMOS else 0


def _ja_avisado(conn, chave):
    return conn.execute(select(db.alertas_custo.c.chave).where(db.alertas_custo.c.chave == chave)).first() is not None


def _marcar(conn, chave):
    conn.execute(insert(db.alertas_custo).values(chave=chave, ts=agora()))


def verificar_alertas(conn, cfg, mailer, ref=None):
    """Roda a cada minuto. Um e-mail por crianca ao passar de ALERTA_FRACAO do teto e outro ao esgotar;
    um por dia se a rede bater o disjuntor. Retorna quantos avisos saíram."""
    ref = ref or agora()
    mes = em_sp(ref).strftime('%Y-%m')
    dia = em_sp(ref).strftime('%Y-%m-%d')
    enviados = 0
    teto = teto_crianca(conn, cfg)
    if teto > 0:
        criancas = conn.execute(select(db.criancas.c.id, db.criancas.c.id_rede, db.criancas.c.apelido)
                                .where(db.criancas.c.ativa.is_(True))).mappings().all()
        for c in criancas:
            gasto = gasto_crianca_mes(conn, c['id_rede'], cfg, ref)
            for nivel, limiar in (('100', teto), ('80', teto * cfg.ALERTA_FRACAO)):
                if gasto >= limiar:
                    chave = f"crianca:{c['id']}:{mes}:{nivel}"
                    if not _ja_avisado(conn, chave):
                        _marcar(conn, chave)
                        # Em minutos, nunca em dinheiro; e sempre dizendo que e so das ligacoes com celular.
                        usados = uso_crianca_mes(conn, c['id_rede'], cfg, ref)['usados']
                        if nivel == '100':
                            assunto = f"{c['apelido']} chegou ao limite de minutos com celular deste mês"
                            corpo = (f"{c['apelido']} (ID {c['id_rede']}) já falou {usados} minutos com celular em {mes} e chegou ao "
                                     f"limite do mês. As ligações com celular dessa linha ficam bloqueadas até o mês virar; "
                                     f"ligações entre crianças continuam normais.\n\n"
                                     f"Para liberar, aumente o limite mensal por linha (REDE_TETO_CRIANCA_MES no portal.env) "
                                     f"ou aguarde o próximo mês.")
                        else:
                            restam_saida = segundos_permitidos(conn, cfg, c['id_rede'], 'saida', ref) // 60
                            restam_entrada = segundos_permitidos(conn, cfg, c['id_rede'], 'entrada', ref) // 60
                            assunto = (f"{c['apelido']} já usou {int(cfg.ALERTA_FRACAO * 100)}% dos minutos com celular "
                                       f"deste mês")
                            corpo = (f"{c['apelido']} (ID {c['id_rede']}) já falou {usados} minutos com celular em {mes}. "
                                     f"Ainda cabem cerca de {restam_saida} minutos ligando para o celular ou {restam_entrada} "
                                     f"recebendo do celular. Só ligações com celular contam; entre crianças não há limite.")
                        mailer.enviar(cfg.ALERTA_EMAIL, assunto, corpo)
                        auditoria.registrar(conn, 'teto_alerta_enviado', 'sistema', objeto_tipo='crianca', objeto_id=c['id'],
                                            detalhes={'nivel': nivel, 'mes': mes, 'gasto': gasto})
                        enviados += 1
                    break   # so o nivel mais alto atingido
    if cfg.TETO_REDE_DIA > 0:
        gasto = gasto_rede_dia(conn, cfg, ref)
        if gasto >= cfg.TETO_REDE_DIA:
            chave = f'rede:{dia}'
            if not _ja_avisado(conn, chave):
                _marcar(conn, chave)
                mailer.enviar(cfg.ALERTA_EMAIL, f'Rede chegou ao teto diário de ligações com celular (R$ {cfg.TETO_REDE_DIA:.2f})',
                              f'As ligações com celular de toda a rede somaram R$ {gasto:.2f} em {dia} e foram pausadas até amanhã. '
                              f'Se não for uso normal, confira o histórico no painel da ONG.')
                auditoria.registrar(conn, 'teto_rede_alerta_enviado', 'sistema', detalhes={'dia': dia, 'gasto': gasto})
                enviados += 1
    if cfg.TETO_REDE_MES > 0:
        gasto = gasto_rede_mes(conn, cfg, ref)
        for nivel, limiar in (('100', cfg.TETO_REDE_MES), ('80', cfg.TETO_REDE_MES * cfg.ALERTA_FRACAO)):
            if gasto >= limiar:
                chave = f'rede-mes:{mes}:{nivel}'
                if not _ja_avisado(conn, chave):
                    _marcar(conn, chave)
                    if nivel == '100':
                        assunto = f'Rede chegou ao orçamento mensal de ligações com celular (R$ {cfg.TETO_REDE_MES:.2f})'
                        corpo = (f'As ligações com celular de toda a rede somaram R$ {gasto:.2f} em {mes} e ficam pausadas '
                                 f'até o mês virar. Entre crianças continua funcionando.')
                    else:
                        assunto = f'Rede já usou {int(cfg.ALERTA_FRACAO * 100)}% do orçamento mensal de celular'
                        corpo = (f'As ligações com celular somaram R$ {gasto:.2f} de R$ {cfg.TETO_REDE_MES:.2f} em {mes}. '
                                 f'É o gatilho combinado para pensar em doações ou em trocar de plano na operadora.')
                    mailer.enviar(cfg.ALERTA_EMAIL, assunto, corpo)
                    auditoria.registrar(conn, 'teto_rede_mes_alerta_enviado', 'sistema', detalhes={'nivel': nivel, 'mes': mes, 'gasto': gasto})
                    enviados += 1
                break   # so o nivel mais alto atingido
    return enviados


def resumo_mes(conn, cfg, ref=None):
    """Para o painel: quanto a rede gastou com celular no mes, a projecao ate o fim do mes e os totais de uso.
    Sem discriminar crianca: o painel mostra a rede, nao as familias."""
    ref = ref or agora()
    hoje = em_sp(ref)
    mes = hoje.strftime('%Y-%m')
    dias_no_mes = calendar.monthrange(hoje.year, hoje.month)[1]
    gasto = gasto_rede_mes(conn, cfg, ref)
    rows = [r for r in _rows(conn, "timestamp LIKE :m", {'m': mes + '%'})
            if (_saida(r) or _entrada(r)) and r['status'] == 'ALLOWED' and r['duration_seconds']]
    totais = {'ligacoes': len(rows),
              'min_saida': sum(math.ceil(r['duration_seconds'] / 60) for r in rows if _saida(r)),
              'min_entrada': sum(math.ceil(r['duration_seconds'] / 60) for r in rows if _entrada(r)),
              'min_vono': sum(math.ceil(r['duration_seconds'] / 60) for r in rows if r['tronco'] == 'vono'),
              'min_nvoip': sum(math.ceil(r['duration_seconds'] / 60) for r in rows if r['tronco'] != 'vono')}
    teto_vono = teto_vono_minutos(cfg)
    vono = {'canais': cfg.VONO_CANAIS, 'teto': teto_vono, 'minutos': totais['min_vono'],
            'pct': int(round(totais['min_vono'] / teto_vono * 100)) if teto_vono else None}
    return {'mes': mes, 'gasto': gasto, 'teto_rede': cfg.TETO_REDE_MES, 'vono': vono,
            'pct': int(round(gasto / cfg.TETO_REDE_MES * 100)) if cfg.TETO_REDE_MES > 0 else None,
            'projecao': round(gasto / hoje.day * dias_no_mes, 2), 'teto_crianca': teto_crianca(conn, cfg),
            'criancas_com_celular': criancas_com_celular(conn), 'totais': totais,
            'tarifa_saida': cfg.TARIFA_SAIDA_MIN, 'tarifa_entrada': cfg.TARIFA_ENTRADA_MIN}
