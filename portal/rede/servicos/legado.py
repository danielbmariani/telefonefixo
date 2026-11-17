"""
legado.py — Importa a rede antiga (telefone-fixo.duckdns.org, ramais de 3 digitos) para esta central (doc 21).

O que entra, e de onde:
  contas     `users` do SQLite antigo: e-mail, nome e o hash de senha, que e o mesmo PBKDF2 `salt:hash` deste
             portal; a familia entra com a senha de sempre. E-mail que ja tem conta aqui e reaproveitado, sem
             mexer em nada dela.
  criancas   `devices` ativados (user_id preenchido): o ramal de 3 digitos vira o id_rede (ids.ID_LEGADO_RE), o
             nome vira apelido (normalizado, unico) e nome falado. A senha SIP vem do pjsip_wizard.conf do
             servidor antigo, porque e a que esta gravada no aparelho; sem ela a crianca nao entra. O ramal ps_*
             nasce em TCP sem cifra e sem transporte fixo (criancas.CIFRAGENS['legado']): o aparelho continua
             exatamente como foi configurado em 2026.
  telefones  um por crianca, modelo 'legado' (telefones.criar_legado): sem MAC, sem GDMS, sem XML.
  amizades   `permissions`: par com as duas direcoes vira amizade aceita; so uma direcao vira pedido pendente,
             sem e-mail (a outra familia ve no site quando entrar).
  horarios   `schedules`, mesma convencao de dia (0 = segunda).
  ligacoes   `call_logs` dos ultimos RETENCAO_CHAMADAS_DIAS dias (o resto a retencao ja resumiria).

Nao entram: consentimentos (a familia aceita os termos no primeiro login), o celular dos pais por Groundwire
(ramais 9XXX) e o grupo pelo 0 + ramal (decisoes de 17/11/2026, doc 21).

Roda quantas vezes for preciso: o que ja existe e pulado. `flask importar-legado --simular` mostra o que faria
e desfaz. Os aparelhos nao sao tocados: continuam apontando para o IP antigo, que passa a encaminhar a porta
SIP para esta central (deploy/rede-antiga.sh).
"""

import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, insert, and_

from .. import db, auditoria, ids, voz
from ..tempo import agora, TZ_SP
from . import contas, criancas as svc_cri, telefones as svc_tel, amizades as svc_ami, horarios as svc_hor
from .contas import ErroUsuario

ATOR = 'importar-legado'


def ler_senhas_wizard(texto):
    """{ramal: senha} das secoes [0XX] do pjsip_wizard.conf (inbound_auth/password). Secoes de 4 digitos
    (9XXX, celular dos pais) ficam de fora."""
    senhas, atual = {}, None
    for linha in texto.splitlines():
        l = linha.strip()
        m = re.match(r'^\[(\d{3,4})\]$', l)
        if m:
            atual = m.group(1)
            continue
        m = re.match(r'^inbound_auth/password\s*=\s*(\S+)', l)
        if m and atual and ids.e_legado(atual):
            senhas[atual] = m.group(1)
    return senhas


def apelido_de(nome, ramal, existe):
    """'Ana e Bia' -> 'ana_e_bia', 'Téo' -> 'teo'. Valido para ids.validar_nick e livre (existe: apelido -> bool).
    Curto, proibido ou repetido ganha o ramal no fim ('jo067'); sem nome aproveitavel vira 'crianca067'."""
    base = unicodedata.normalize('NFKD', nome or '').encode('ascii', 'ignore').decode().lower()
    base = re.sub(r'[^a-z0-9]+', '_', base).strip('_')
    base = re.sub(r'^[^a-z]+', '', base)[:20].rstrip('_')
    for candidato in (base, f'{base[:17]}{ramal}', f'crianca{ramal}'):
        try:
            n = ids.validar_nick(candidato)
        except ValueError:
            continue
        if not existe(n):
            return n
    raise ErroUsuario(f'não achei apelido livre para {nome!r} (ramal {ramal})')


def _dt(texto):
    """'2026-03-05 20:07:13' (UTC, como o datetime('now') do SQLite grava) -> datetime aware; None se nao der."""
    try:
        return datetime.strptime((texto or '').strip(), '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _nome_falado(child_name):
    try:
        return svc_cri.validar_nome(child_name)
    except ErroUsuario:
        return None


def importar(conn, cfg, caminho_db, senhas, dias_historico=None, simular=False):
    """Importa tudo o que ainda nao existe. Retorna o relatorio (dict) que `resumo()` imprime.
    simular: quem chama vai desfazer a transacao; aqui so evita o efeito que fica fora dela (os wav da voz)."""
    rel = {'contas_criadas': [], 'contas_reusadas': [], 'criancas': [], 'puladas': [], 'amizades_aceitas': 0,
           'amizades_pendentes': 0, 'horarios': 0, 'chamadas': 0, 'avisos': []}
    antigo = sqlite3.connect(f'file:{caminho_db}?mode=ro', uri=True)
    antigo.row_factory = sqlite3.Row
    try:
        users = {u['id']: u for u in antigo.execute('SELECT * FROM users')}
        devices = antigo.execute('SELECT * FROM devices WHERE user_id IS NOT NULL ORDER BY extension').fetchall()

        # --- contas ---
        familia_do_user = {}
        for d in devices:
            u = users.get(d['user_id'])
            if not u or u['id'] in familia_do_user:
                continue
            try:
                email = contas.validar_email(u['email'])
            except ErroUsuario:
                rel['avisos'].append(f'usuário {u["id"]}: e-mail inválido, crianças dele ficam de fora')
                continue
            f = contas.por_email(conn, email)
            if f:
                familia_do_user[u['id']] = f['id']
                rel['contas_reusadas'].append(email)
                if f['papel'] != 'familia':
                    rel['avisos'].append(f'{email} é conta de {f["papel"]} aqui: as crianças entram nela mesmo assim')
                continue
            hash_ = u['password_hash'] or ''
            if ':' not in hash_:
                rel['avisos'].append(f'{email}: hash de senha em formato desconhecido; vai precisar de "esqueci a senha"')
                hash_ = 'x'
            criado = _dt(u['created_at']) or agora()
            fid = conn.execute(insert(db.familias).values(
                email=email, senha_hash=hash_, nome=(u['name'] or '').strip()[:80], papel='familia',
                verificado_em=criado, criado_em=criado)).inserted_primary_key[0]
            auditoria.registrar(conn, 'conta_importada_legado', 'operador', ATOR, 'familia', fid,
                                detalhes={'user_antigo': u['id'], 'criado_em_antigo': u['created_at']})
            familia_do_user[u['id']] = fid
            rel['contas_criadas'].append(email)

        # --- criancas, ramais, telefones ---
        por_ramal = {}      # ramal -> crianca (importada agora ou que ja existia)
        novas = set()
        for d in devices:
            ramal = (d['extension'] or '').strip()
            if not ids.e_legado(ramal):
                rel['puladas'].append((ramal, 'ramal fora do padrão 0XX'))
                continue
            existente = svc_cri.por_id_rede(conn, ramal)
            if existente:
                por_ramal[ramal] = existente
                rel['puladas'].append((ramal, 'já existe'))
                continue
            fid = familia_do_user.get(d['user_id'])
            if not fid:
                rel['puladas'].append((ramal, 'sem conta'))
                continue
            senha = senhas.get(ramal)
            if not senha:
                rel['puladas'].append((ramal, 'sem senha SIP no pjsip_wizard.conf'))
                continue
            if len(svc_cri.listar(conn, fid)) >= 6:
                rel['puladas'].append((ramal, 'conta já tem 6 crianças'))
                continue

            def existe(n):
                return conn.execute(select(db.criancas.c.id).where(db.criancas.c.apelido == n)).first() is not None
            apelido = apelido_de(d['child_name'], ramal, existe)
            nome = _nome_falado(d['child_name'])
            criado = _dt(d['created_at']) or agora()
            cid = conn.execute(insert(db.criancas).values(
                familia_id=fid, apelido=apelido, id_rede=ramal, nome=nome, senha_sip=senha, criado_em=criado,
                ativa=True)).inserted_primary_key[0]
            svc_cri._criar_ramal(conn, ramal, senha, apelido, 'legado')
            auditoria.registrar(conn, 'crianca_importada_legado', 'operador', ATOR, 'crianca', cid,
                                detalhes={'id_rede': ramal, 'apelido': apelido, 'device_antigo': d['id']})
            auditoria.registrar(conn, 'ramal_criado', 'sistema', None, 'crianca', cid,
                                detalhes={'id_rede': ramal, 'legado': True})
            crianca = svc_cri.por_id(conn, cid)
            svc_tel.criar_legado(conn, crianca, f'Rede antiga: ramal {ramal}', 'operador', ATOR, informado_em=criado)
            try:
                if not simular:
                    voz.gerar_apelido(cfg, ramal, apelido)
                    if nome:
                        voz.gerar_nome(cfg, ramal, nome)
            except Exception as e:
                auditoria.registrar(conn, 'voz_falhou', 'sistema', None, 'crianca', cid, detalhes={'erro': str(e)[:200]})
            por_ramal[ramal] = crianca
            novas.add(ramal)
            rel['criancas'].append((ramal, apelido, nome or ''))

        # --- amizades: permissions sao unidirecionais; as duas direcoes = aceita, uma = pendente ---
        pares = {}
        for p in antigo.execute('SELECT d.extension AS de, p.allowed_extension AS para, p.created_at '
                                'FROM permissions p JOIN devices d ON d.id = p.device_id'):
            a, b = (p['de'] or '').strip(), (p['para'] or '').strip()
            if a in por_ramal and b in por_ramal and a != b:
                pares.setdefault(tuple(sorted((a, b))), {})[(a, b)] = _dt(p['created_at']) or agora()
        for (a, b), direcoes in sorted(pares.items()):
            ca, cb = por_ramal[a], por_ramal[b]
            if svc_ami._par(conn, ca['id'], cb['id']):
                continue
            if len(direcoes) == 2:
                ts = sorted(direcoes.values())
                conn.execute(insert(db.amizades).values(de_crianca_id=ca['id'], para_crianca_id=cb['id'], estado='aceita',
                                                        criado_em=ts[0], respondido_em=ts[1]))
                rel['amizades_aceitas'] += 1
            else:
                (de, para), ts = next(iter(direcoes.items()))
                conn.execute(insert(db.amizades).values(de_crianca_id=por_ramal[de]['id'], para_crianca_id=por_ramal[para]['id'],
                                                        estado='pendente', criado_em=ts))
                rel['amizades_pendentes'] += 1
        if pares:
            auditoria.registrar(conn, 'amizades_importadas_legado', 'operador', ATOR,
                                detalhes={'aceitas': rel['amizades_aceitas'], 'pendentes': rel['amizades_pendentes']})

        # --- horarios (so das criancas que entraram agora) ---
        for s in antigo.execute('SELECT d.extension, s.day_of_week, s.start_time, s.end_time '
                                'FROM schedules s JOIN devices d ON d.id = s.device_id'):
            ramal = (s['extension'] or '').strip()
            if ramal not in novas:
                continue
            ini, fim = (s['start_time'] or '')[:5], (s['end_time'] or '')[:5]
            if not (svc_hor.TIME_RE.match(ini) and svc_hor.TIME_RE.match(fim) and ini < fim and 0 <= s['day_of_week'] <= 6):
                rel['avisos'].append(f'horário inválido do ramal {ramal} ignorado: {s["day_of_week"]} {ini}-{fim}')
                continue
            conn.execute(insert(db.horarios).values(crianca_id=por_ramal[ramal]['id'], dia_semana=int(s['day_of_week']),
                                                    inicio=ini, fim=fim))
            rel['horarios'] += 1

        # --- ligacoes recentes (as mais antigas a retencao ja teria resumido) ---
        dias = cfg.RETENCAO_CHAMADAS_DIAS if dias_historico is None else dias_historico
        desde = (datetime.now(TZ_SP) - timedelta(days=dias)).strftime('%Y-%m-%d %H:%M:%S')
        ramais = tuple(por_ramal)
        if ramais and dias > 0:
            marcas = ','.join('?' * len(ramais))
            for c in antigo.execute(f'SELECT caller_ext, callee_ext, timestamp, status, duration_seconds, block_reason '
                                    f'FROM call_logs WHERE timestamp >= ? AND (caller_ext IN ({marcas}) OR callee_ext IN ({marcas})) '
                                    f'ORDER BY id', (desde, *ramais, *ramais)):
                ja = conn.execute(select(db.call_logs.c.id).where(and_(
                    db.call_logs.c.caller_ext == c['caller_ext'], db.call_logs.c.callee_ext == c['callee_ext'],
                    db.call_logs.c.timestamp == c['timestamp']))).first()
                if ja:
                    continue
                conn.execute(insert(db.call_logs).values(
                    caller_ext=c['caller_ext'], callee_ext=c['callee_ext'], timestamp=c['timestamp'], status=c['status'],
                    duration_seconds=c['duration_seconds'], block_reason=c['block_reason']))
                rel['chamadas'] += 1
    finally:
        antigo.close()
    auditoria.registrar(conn, 'importacao_legado_executada', 'operador', ATOR,
                        detalhes={k: (len(v) if isinstance(v, list) else v) for k, v in rel.items()})
    return rel


def resumo(rel, simulado=False):
    linhas = [('SIMULAÇÃO: nada foi gravado' if simulado else 'Importação gravada')]
    linhas.append(f'contas criadas: {len(rel["contas_criadas"])}' + (f' ({", ".join(rel["contas_criadas"])})' if rel['contas_criadas'] else ''))
    linhas.append(f'contas reaproveitadas: {len(rel["contas_reusadas"])}' + (f' ({", ".join(rel["contas_reusadas"])})' if rel['contas_reusadas'] else ''))
    linhas.append(f'crianças: {len(rel["criancas"])}')
    for ramal, apelido, nome in rel['criancas']:
        linhas.append(f'  {ramal}  {apelido}' + (f'  ({nome})' if nome else ''))
    for ramal, motivo in rel['puladas']:
        linhas.append(f'  {ramal}  pulado: {motivo}')
    linhas.append(f'amizades: {rel["amizades_aceitas"]} aceitas, {rel["amizades_pendentes"]} pendentes')
    linhas.append(f'horários: {rel["horarios"]}   ligações: {rel["chamadas"]}')
    for a in rel['avisos']:
        linhas.append(f'aviso: {a}')
    return '\n'.join(linhas)
