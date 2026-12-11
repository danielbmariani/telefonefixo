#!/usr/bin/env python3
"""
grandstream_xml.py — Gera o arquivo de provisionamento cfgMAC.xml para
telefones Grandstream (GXP1610, GRP26xx) e adaptadores HT80x.

O formato e o dos guias da Grandstream:

    <?xml version="1.0" encoding="UTF-8"?>
    <gs_provision version="1">
      <mac>000B82AABBCC</mac>
      <config version="1">
        <P271>1</P271>
        ...
      </config>
    </gs_provision>

Os P-values de conta SIP, rede e audio sao os mesmos que o
configurar-telefone.sh grava hoje pela API HTTP do aparelho. Os P-values de
provisionamento e de trava estao marcados como A CONFIRMAR: precisam ser
validados em bancada contra o Admin Guide de cada modelo antes de uso real.

Uso como modulo:

    from grandstream_xml import gerar_xml, pvalues_sip, pvalues_provisionamento
    pv = pvalues_sip('sip.rede.org', '345678', 'senha', 'jose07', modelo='gxp')
    pv.update(pvalues_provisionamento('https://prov.rede.org/p/TOKEN'))
    xml = gerar_xml('00:0b:82:aa:bb:cc', pv)

Uso na linha de comando:

    python3 grandstream_xml.py --mac 00:0b:82:aa:bb:cc --servidor sip.rede.org \
        --ramal 345678 --senha S3nh4 --nome jose07 --modelo gxp \
        --config-url https://prov.rede.org/p/TOKEN > cfg000b82aabbcc.xml
"""

import argparse
import hashlib
import re
import sys
from xml.sax.saxutils import escape

MAC_RE = re.compile(r'^[0-9A-F]{12}$')

MODELOS = ('gxp', 'grp', 'grpw', 'ht')   # grpw = GRP2602W (Wi-Fi): mesmos P-values do grp


# Letras que nao existem em hexadecimal e costumam ser lidas no lugar de um digito da etiqueta.
CONFUSOES_HEX = str.maketrans({'O': '0', 'Q': '0', 'D': 'D', 'I': '1', 'L': '1', 'S': '5', 'Z': '2', 'G': '6'})


def normalizar_mac(mac):
    """Aceita '00:0b:82:aa:bb:cc', '00-0B-82-AA-BB-CC' ou '000b82aabbcc'.
    Troca letras que nao existem em hex pelo digito parecido (O->0, I/L->1, S->5, Z->2, G->6):
    como um MAC so tem 0-9 e A-F, a troca nunca e ambigua. Retorna 12 hex maiusculos.
    Levanta ValueError se invalido."""
    limpo = re.sub(r'[^0-9A-Fa-f]', '', (mac or '').upper().translate(CONFUSOES_HEX))
    if not MAC_RE.match(limpo):
        raise ValueError(f'MAC invalido: {mac!r}')
    return limpo


def nome_arquivo(mac):
    """Nome que o aparelho pede ao servidor: cfg<mac minusculo>.xml."""
    return f'cfg{normalizar_mac(mac).lower()}.xml'


CIFRAGENS = ('nenhuma', 'transicao', 'exigida')


def pvalues_linha(servidor, cifragem='nenhuma', porta_tls=5061, nome_certificado=None):
    """Endereco da central, transporte do SIP e cifragem da voz. Nao tem segredo: pode ir pelo GDMS.
    Referencia: bancada/referencia-pvalues/grp260x_config_1.0.7.74.txt.
      P130   SIP Transport: 1 = TCP, 2 = TLS
      P2329  SIP URI Scheme when using TLS: 0 = sip (o Asterisk nao lida bem com sips)
      P183   SRTP Mode: 0 = desligado, 1 = ligado sem obrigar, 2 = ligado e obrigatorio
      P2367  Validate Certification Chain: 1 = so aceita certificado de autoridade que o aparelho conhece
      P2311  Check Domain Certificates: 1 = o nome do servidor (P47) tem de estar no certificado
    nenhuma: TCP na porta padrao, voz sem cifra. transicao: TLS + SRTP sem obrigar (migracao de aparelho
    que ja esta em uso). exigida: TLS + SRTP obrigatorio. Casa com criancas.CIFRAGENS (lado da central).
    nome_certificado (so com TLS): o aparelho aponta para esse nome em vez de `servidor` e confere cadeia e nome;
    com o IP no P47 a conferencia do nome falha e o aparelho nao registra (bancada B27). Sem ele, as duas
    conferencias vao desligadas de forma explicita, para a configuracao do nosso servidor valer sempre."""
    if cifragem not in CIFRAGENS:
        raise ValueError(f'cifragem deve ser uma de {CIFRAGENS}')
    if cifragem == 'nenhuma':
        return {'P47': servidor, 'P130': '1', 'P2329': '0', 'P183': '0', 'P2311': '0', 'P2367': '0'}
    confere = '1' if nome_certificado else '0'
    return {'P47': f'{nome_certificado or servidor}:{int(porta_tls)}', 'P130': '2', 'P2329': '0',
            'P183': '1' if cifragem == 'transicao' else '2', 'P2311': confere, 'P2367': confere}


def pvalues_sip(servidor, ramal, senha_sip, nome_exibicao, modelo='gxp', cifragem='nenhuma', porta_tls=5061,
                nome_certificado=None):
    """P-values de conta SIP, NAT, transporte e audio.
    Copiados do configurar-telefone.sh (passo [3/7]). Transporte e cifragem: pvalues_linha."""
    if modelo not in MODELOS:
        raise ValueError(f'modelo deve ser um de {MODELOS}')
    if not re.match(r'^\d{3,7}$', ramal):
        raise ValueError(f'ramal invalido: {ramal!r}')
    if not senha_sip or len(senha_sip) < 12:
        raise ValueError('senha SIP deve ter pelo menos 12 caracteres')
    if not nome_exibicao:
        raise ValueError('nome de exibicao vazio')

    pv = {
        'P271': '1',          # Account Active
        'P35': ramal,         # SIP User ID
        'P36': ramal,         # SIP Authenticate ID
        'P34': senha_sip,     # SIP Authentication Password
        'P3': nome_exibicao,  # Display Name (apelido; aparece no visor de quem recebe)
        'P52': '2',           # NAT Traversal = Keep-Alive
        'P31': '1',           # SIP Registration = Yes
        'P32': '2',           # Register Expiration = 2 min
        'P81': '1',           # Unregister on Reboot = Yes
        'P57': '9',           # Vocoder 1 = G.722
        'P58': '0',           # Vocoder 2 = PCMU
        'P59': '8',           # Vocoder 3 = PCMA
    }
    # Primary SIP Server, transporte (TCP ou TLS; nunca UDP, que o SIP ALG dos roteadores corrompe) e SRTP
    pv.update(pvalues_linha(servidor, cifragem, porta_tls, nome_certificado))
    if modelo in ('gxp', 'grp', 'grpw'):
        pv['P72'] = '1'       # Use # as Dial Key (ramal + # envia)
    else:
        # Especificos de FXS (HT80x), iguais ao script atual
        pv.update({
            'P133': '1',      # Jitter Buffer Type = Adaptive
            'P132': '1',      # Jitter Buffer Length = Medium
            'P50': '0',       # VAD = Disabled
            'P824': '0',      # Line Echo Canceller = Enabled
            'P4441': '0',     # Network Echo Suppressor = Enabled
            'P291': '1',      # Symmetric RTP = Yes
        })
    return pv


def pvalues_provisionamento(config_url, intervalo_min=1440, modelo='grp'):
    """P-values para o aparelho continuar buscando configuracao no nosso servidor.
    GRP2601 (lidos do template do GDMS em 2026-10-23, bancada B04):
      P212   Config Upgrade Via: 0=TFTP 1=HTTP 2=HTTPS
      P237   Config Server Path
      P194   Automatic Upgrade: 0=No 1=Yes
      P193   Automatic Upgrade check interval, minutos
      P238   Firmware Upgrade and Provisioning: 0=sempre checa firmware, 1=so se prefixo mudar,
             2=pula firmware (nao servimos firmware; evita 404 a cada boot)
      P145   Allow DHCP Option 43/66 to Override Server: 0 (roteador nao pode redirecionar)
      P1414  3CX Auto Provision: 0 (um PBX 3CX na LAN nao pode capturar o telefone)
    HT80x: Config Upgrade Via e P6767 (guias HT80x); demais iguais. A CONFIRMAR no HT802V2."""
    if not config_url.startswith(('http://', 'https://')):
        raise ValueError('config_url deve comecar com http:// ou https://')
    via = '2' if config_url.startswith('https://') else '1'
    pv = {
        'P237': config_url,
        'P194': '1',
        'P193': str(int(intervalo_min)),
    }
    if modelo == 'ht':
        pv['P6767'] = via
    else:
        pv.update({'P212': via, 'P238': '2', 'P145': '0', 'P1414': '0'})
    return pv


def senha_usuario_aparelho(senha_admin):
    """Senha do nivel 'user' do aparelho (P196), derivada da admin: nao precisa de coluna nova e
    nunca fica igual a padrao de fabrica. So letras e numeros, como o template exige."""
    return hashlib.sha256(('user:' + senha_admin).encode('utf-8')).hexdigest()[:16]


def _posix_deslocamento(delta):
    """utcoffset -> deslocamento POSIX (sinal invertido): UTC-3 vira '+3', UTC+5:30 vira '-5:30'."""
    minutos = -int(delta.total_seconds() // 60)
    horas, resto = divmod(abs(minutos), 60)
    return f"{'+' if minutos >= 0 else '-'}{horas}" + (f':{resto:02d}' if resto else '')


def _posix_regra(zona, dia, ano):
    """Regra POSIX 'Mm.w.d[/h[:mm]]' da transicao que acontece entre o meio-dia da vespera e o meio-dia de `dia`:
    m = mes, w = semana do mes (5 = ultima), d = dia da semana (0 = domingo), hora no horario que valia antes."""
    from datetime import datetime, timedelta, timezone
    from calendar import monthrange
    ini = datetime(ano, dia.month, dia.day, 12, tzinfo=timezone.utc) - timedelta(days=1)
    fim = ini + timedelta(days=1)
    antes = ini.astimezone(zona).utcoffset()
    while (fim - ini) > timedelta(minutes=1):
        meio = ini + (fim - ini) / 2
        if meio.astimezone(zona).utcoffset() == antes:
            ini = meio
        else:
            fim = meio
    # fim e o primeiro minuto com o deslocamento novo; a hora da regra e a local no deslocamento antigo
    local = (fim.astimezone(timezone.utc) + antes).replace(tzinfo=None)
    semana = (local.day - 1) // 7 + 1
    if local.day + 7 > monthrange(ano, local.month)[1]:
        semana = 5
    d = (local.weekday() + 1) % 7
    hora = f'{local.hour}' + (f':{local.minute:02d}' if local.minute else '')
    return f'M{local.month}.{semana}.{d}' + ('' if hora == '2' else f'/{hora}')


def posix_tz(fuso='America/Sao_Paulo'):
    """Texto POSIX do fuso para o P246, calculado da base IANA do sistema (zoneinfo).
    Sem horario de verao: 'UTC+3' (UTC-3; o sinal e invertido). Com horario de verao: nome, deslocamento,
    nome do verao, deslocamento do verao e as duas regras de transicao do ano corrente, como
    'EST5EDT4,M3.2.0,M11.1.0' ou 'GMT0BST-1,M3.5.0/1,M10.5.0'. Nomes so com letras (o aparelho aceita
    qualquer coisa alfabetica; '-03' nao serve), por isso as abreviaturas numericas viram STD/DST."""
    import re
    from datetime import datetime, date, timedelta
    from zoneinfo import ZoneInfo
    zona, ano = ZoneInfo(fuso), datetime.now().year
    meio_dias = [datetime(ano, 1, 1, 12, tzinfo=zona) + timedelta(days=i) for i in range(366)]
    meio_dias = [d for d in meio_dias if d.year == ano]
    deslocamentos = {d.utcoffset() for d in meio_dias}
    if len(deslocamentos) == 1:
        return 'UTC' + _posix_deslocamento(deslocamentos.pop())
    padrao = next(d for d in meio_dias if not d.dst())
    verao = next(d for d in meio_dias if d.dst())

    def nome(d, reserva):
        n = d.tzname() or ''
        return n if re.fullmatch(r'[A-Za-z]{3,}', n) else reserva

    transicoes = [d for d, ant in zip(meio_dias[1:], meio_dias) if d.utcoffset() != ant.utcoffset()]
    if len(transicoes) != 2:
        return 'UTC' + _posix_deslocamento(padrao.utcoffset())   # fuso exotico: fica no horario padrao
    inicio = next(t for t in transicoes if t.dst())
    fim = next(t for t in transicoes if not t.dst())
    return (f'{nome(padrao, "STD")}{_posix_deslocamento(padrao.utcoffset())}'
            f'{nome(verao, "DST")}{_posix_deslocamento(verao.utcoffset())},'
            f'{_posix_regra(zona, date(ano, inicio.month, inicio.day), ano)},'
            f'{_posix_regra(zona, date(ano, fim.month, fim.day), ano)}')


def pvalues_relogio(fuso='America/Sao_Paulo'):
    """Fuso do relogio do visor (GRP260x). No automatico, o aparelho aplica ao Brasil a regra antiga de horario
    de verao (BRST+3BRDT+2,M11.1.0,M2.3.0) e fica uma hora adiantado de novembro a fevereiro (visto em 06/11/2026).
      P64   Time Zone: 'customize' = usa o P246
      P246  Self Defined Time Zone, formato POSIX (posix_tz): 'UTC+3' e UTC-3 sem horario de verao
      P143  Allow DHCP Option 2 to Override Time Zone: 0 (o roteador da casa nao muda o fuso)
      P122  Time Display Format: 1 = 24 horas (de fabrica vem 12 horas, com AM/PM)
      P102  Date Display Format: 2 = dd-mm-aaaa
    O fuso e o da familia (familias.fuso, rede/fusos.py); fora do Brasil, com horario de verao, vao as regras."""
    return {'P64': 'customize', 'P246': posix_tz(fuso), 'P143': '0', 'P122': '1', 'P102': '2'}


def pvalues_visor():
    """Luz do visor (GRP260x, template 1.0.7.74, "Preferences/Display Control"). De fabrica o visor fica aceso
    o tempo todo em casa (GRP2602W, 16/11/2026): o brilho em repouso e 1 (de 0 a 8) e uma chamada perdida
    mantem a luz acesa. Num telefone de crianca, no quarto, a luz incomoda a noite.
      P334   Backlight Brightness, Active: 8 (em uso, luz cheia)
      P335   Backlight Brightness, Idle: 0 (em repouso, apagada)
      P8356  Active Backlight Timeout, minutos ate considerar repouso: 1
      P351   Enable Missed Call Backlight: 2 = nao acende a luz, so pisca o LED de aviso
    Provado em 16/11/2026: o GRP2602W buscou o XML novo na checagem periodica (12:16, dez minutos depois do
    deploy, sem reconfigurar nem religar) e a luz apagou. O aparelho aplica o XML mesmo sem mudar a versao."""
    return {'P334': '8', 'P335': '0', 'P8356': '1', 'P351': '2'}


# Teclas que uma crianca aperta sem querer (11/12/2026, depois do caso do Mute em B33). Ficam ligados so os
# numeros, * e #, o gancho, o viva-voz, o volume da ligacao, as setas (paginas das teclas de amigos) e as teclas
# de linha. Referencia: bancada/referencia-pvalues/grp260x_config_1.0.7.74.txt; bancada B34. Cada entrada:
# P-value: (valor travado, valor de fabrica).
#   P22441 Enable Mute Key In Call: 1 = nao (existe desde o firmware 1.0.3.42)
#   P1312  HEADSET Key Mode: 2 = tecla desligada (senao o audio vai para um fone que nao existe)
#   P22600 Voicemail Key Mode: 1 = tecla Mensagem desligada
#   P1341  Enable Transfer: 1 = nao          P1311  Enable Conference: 1 = nao
#   P91    Enable Call Waiting: 1 = nao (sem softkeys a crianca nao atende a segunda ligacao; quem liga ouve ocupado)
#   P8352  Speaker Ring Volume, 0 a 8: 4     P8392  Lock Speaker Volume: 1 = so o toque (a tecla de volume nao
#          zera o toque; o volume durante a ligacao continua livre)
#   P2939 + P8348  softkeys em repouso: lista propria, vazia (saem Menu, Historico, Contatos, Redial, DND)
#   P2923 + P2925..P2935  softkeys na ligacao: so encerrar, atender, apagar digito e discar; sem Hold, nova
#          chamada, troca, transferencia, conferencia e gravacao. "Resume" fica no estado em espera por seguranca.
TRAVAS_TECLAS_GRP = {
    'P22441': ('1', '0'), 'P1312': ('2', '0'), 'P22600': ('1', '0'), 'P1341': ('1', '0'), 'P1311': ('1', '0'),
    'P91': ('1', '0'), 'P8352': ('4', '4'), 'P8392': ('1', '0'),
    'P2939': ('1', '0'), 'P8348': ('', 'Custom-Menu,Custom-History,Custom-Contacts,Custom-Redial,Custom-DND'),
    'P2923': ('1', '0'),
    'P2925': ('EndCall,Backspace,Dial', 'EndCall,Backspace,Dial,Custom-Contacts,Custom-History'),
    'P2926': ('Answer', 'Answer,Reject,Forward,Custom-Silence'),
    'P2927': ('EndCall', 'EndCall,ConfCall'),
    'P2928': ('EndCall', 'EndCall,ConfCall,NewCall,Swap,Transfer,Record,Custom-Hold,Custom-NoiseShield,DialDTMF'),
    'P2929': ('EndCall,Resume', 'EndCall,Resume,NewCall,ConfCall,Swap,Transfer'),
    'P2930': ('EndCall', 'EndCall,Redial'),
    'P2931': ('Cancel', 'Cancel,Backspace,Transfer,Custom-Contacts,Custom-History'),
    'P2932': ('Cancel', 'Cancel,Dial,Backspace,Custom-Contacts,Custom-History'),
    'P2933': ('EndCall', 'EndCall,ConfRoom,Custom-Hold,Add,Custom-NoiseShield'),
    'P2935': ('EndCall,Backspace,Dial', 'EndCall,Backspace,Dial,Custom-Contacts,Custom-History'),
}


def pvalues_travas(senha_admin, modelo='grp'):
    """Travas para telefone de crianca. Referencia oficial: bancada/referencia-pvalues/
    grp260x_config_1.0.7.74.txt (secao Security Settings) e ht80x_v2_config_1.0.15.3.txt.

    GRP260x (bancada 26/10/2026: sem isso o menu do teclado fica aberto):
      P2     senha admin individual do aparelho
      P196   senha do nivel 'user' (derivada da admin)
      P1357  Configuration via Keypad Menu: 3 = Locked Mode (menu de configuracao fechado)
      P22373 Factory Reset Security Level: 1 = sempre pede senha (crianca nao reseta pelo teclado)
      P1650  Web Access Mode: 0 = so HTTPS (a web so existe na rede da casa, com a senha admin)
      P8469  Enable User Web Access: 0 = desligado
      P276   Enable SSH: 1 = nao (no template 0 = sim, 1 = nao)
      P1565  Mute Key Functions While Idle: 2 = nada (de fabrica, 0, a tecla Mute em repouso liga o
             "Nao perturbe"; 25/11/2026: crianca apertou e o aparelho passou a recusar tudo com 480)
      P8446  Enable DND Feature: 0 = recurso "Nao perturbe" desligado (horario e bloqueio sao do portal)
      e as teclas de TRAVAS_TECLAS_GRP (Mute na ligacao, Headset, Mensagem, softkeys, toque fixo, sem espera)
    HT80x V2 (sem teclado nem visor): P2, P1650 (0 = HTTPS) e P276 (1 = sem SSH)."""
    if not senha_admin or len(senha_admin) < 8:
        raise ValueError('senha admin deve ter pelo menos 8 caracteres')
    pv = {'P2': senha_admin, 'P1650': '0', 'P276': '1'}
    if modelo != 'ht':
        pv.update({'P196': senha_usuario_aparelho(senha_admin), 'P1357': '3', 'P22373': '1', 'P8469': '0',
                   'P1565': '2', 'P8446': '0'})
        pv.update({p: travado for p, (travado, _) in TRAVAS_TECLAS_GRP.items()})
    return pv


# Teclas do GRP260x que podem virar discagem rapida (referencia: bancada/referencia-pvalues/
# grp260x_config_1.0.7.74.txt, secao Virtual Multi-Purpose Keys). A VPK 1 fica como linha (P1363=31,
# e o que o monofone usa). Cada tecla: (modo, conta, descricao, valor). Modo 0 = SpeedDial.
TECLAS_GRP = (('P1365', 'P1366', 'P1467', 'P1468'),        # VPK 2 (segunda tecla de linha do 2601)
              ('P23800', 'P23801', 'P23802', 'P23803'),    # VPK 7 (dinamica)
              ('P23804', 'P23805', 'P23806', 'P23807'))    # VPK 8 (dinamica)


def pvalues_teclas(amigos, modelo='grp'):
    """Discagem rapida nas teclas do aparelho: amigos = [(apelido, id_rede), ...] na ordem das teclas.
    So GRP; o HT80x nao tem teclas. Teclas sem amigo voltam ao padrao (VPK 2 = linha; dinamicas = nada),
    para que remover uma amizade tambem limpe a tecla. Item 2 do doc 12; conferir no aparelho (B21)."""
    if modelo == 'ht':
        return {}
    pv = {}
    for i, (p_modo, p_conta, p_desc, p_valor) in enumerate(TECLAS_GRP):
        if i < len(amigos):
            apelido, id_rede = amigos[i]
            pv.update({p_modo: '0', p_conta: '0', p_desc: str(apelido)[:32], p_valor: str(id_rede)})
        else:
            pv.update({p_modo: '31' if i == 0 else '-1', p_conta: '0', p_desc: '', p_valor: ''})
    return pv


def pvalues_fabrica(modelo='grp'):
    """Configuracao "em branco" enviada ao aparelho quando a familia o remove da rede (28/10/2026):
    desfaz o que o portal mudou, com os valores de fabrica da referencia (bancada/referencia-pvalues):
    conta SIP desligada e vazia, servidor de configuracao de volta ao da Grandstream (P237, P212, P194),
    senhas padrao, menu e reset de fabrica destravados, web em HTTP+HTTPS, teclas limpas. Depois disso
    o aparelho fica como novo para outra familia cadastrar; o reset de fabrica pela API (task/add tipo 2)
    e tentado em seguida e, se funcionar, apaga tambem o que nao listamos aqui."""
    pv = {'P271': '0', 'P47': '', 'P35': '', 'P36': '', 'P34': '', 'P3': '', 'P130': '0', 'P183': '0', 'P2329': '1',
          'P2311': '0', 'P2367': '0',
          'P237': 'fm.grandstream.com/gs', 'P194': '0', 'P2': 'admin', 'P1650': '3', 'P276': '0'}
    if modelo == 'ht':
        pv['P6767'] = '2'
    else:
        pv.update({'P212': '2', 'P238': '0', 'P145': '1', 'P196': '123', 'P1357': '0', 'P22373': '0', 'P8469': '0',
                   'P1565': '0', 'P8446': '1',   # tecla Mute volta a ligar o DND; recurso DND ligado
                   'P64': 'auto', 'P143': '1',
                   'P334': '8', 'P335': '1', 'P8356': '1', 'P351': '0'})   # luz do visor de fabrica
        pv.update({p: fabrica for p, (_, fabrica) in TRAVAS_TECLAS_GRP.items()})   # teclas, softkeys e toque
        pv.update(pvalues_teclas([], 'grp'))
    return pv


def gerar_xml(mac, pvalues, versao=1, incluir_mac=True):
    """Monta o XML. incluir_mac=False gera um arquivo generico (aceito no
    upload manual por qualquer aparelho)."""
    linhas = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<gs_provision version="1">']
    if incluir_mac:
        linhas.append(f'  <mac>{normalizar_mac(mac)}</mac>')
    linhas.append(f'  <config version="{int(versao)}">')
    for chave in sorted(pvalues, key=lambda k: int(k[1:])):
        if not re.match(r'^P\d+$', chave):
            raise ValueError(f'chave invalida: {chave!r}')
        linhas.append(f'    <{chave}>{escape(str(pvalues[chave]))}</{chave}>')
    linhas.append('  </config>')
    linhas.append('</gs_provision>')
    return '\n'.join(linhas) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser(description='Gera cfgMAC.xml Grandstream')
    p.add_argument('--mac', required=True)
    p.add_argument('--servidor', required=True, help='IP ou host SIP')
    p.add_argument('--ramal', required=True, help='ID de 6 digitos (ou ramal)')
    p.add_argument('--senha', required=True, help='senha SIP')
    p.add_argument('--nome', required=True, help='apelido (display name)')
    p.add_argument('--modelo', default='gxp', choices=MODELOS)
    p.add_argument('--config-url', help='URL do servidor de provisionamento')
    p.add_argument('--senha-admin', help='senha admin nova do aparelho')
    p.add_argument('--versao', type=int, default=1)
    p.add_argument('--sem-mac', action='store_true', help='XML generico, sem <mac>')
    a = p.parse_args(argv)

    pv = pvalues_sip(a.servidor, a.ramal, a.senha, a.nome, a.modelo)
    if a.config_url:
        pv.update(pvalues_provisionamento(a.config_url, modelo=a.modelo))
    if a.senha_admin:
        pv.update(pvalues_travas(a.senha_admin, a.modelo))
    sys.stdout.write(gerar_xml(a.mac, pv, a.versao, incluir_mac=not a.sem_mac))
    return 0


if __name__ == '__main__':
    sys.exit(main())
