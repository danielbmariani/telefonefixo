"""Rede antiga (doc 21): importacao do SQLite + pjsip_wizard.conf, IDs de 3 digitos na central e no site."""

import sqlite3
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from conftest import post, cadastrar_e_entrar, criar_crianca, crianca_row, acoes
from rede import seguranca
from rede.servicos import legado, chamadas, amizades, telefones, criancas, reconciliacao, gdms_fila, sip
from rede.servicos.contas import ErroUsuario
from rede.tempo import TZ_SP

SCHEMA_ANTIGO = """
CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, name TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE devices (id INTEGER PRIMARY KEY, registration_code TEXT UNIQUE NOT NULL, extension TEXT UNIQUE NOT NULL,
    child_name TEXT NOT NULL, user_id INTEGER, parent_sip_extension TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE schedules (id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, day_of_week INTEGER NOT NULL,
    start_time TEXT NOT NULL, end_time TEXT NOT NULL);
CREATE TABLE permissions (id INTEGER PRIMARY KEY, device_id INTEGER NOT NULL, allowed_extension TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE call_logs (id INTEGER PRIMARY KEY, caller_ext TEXT NOT NULL, callee_ext TEXT NOT NULL,
    timestamp TEXT NOT NULL, status TEXT NOT NULL, duration_seconds INTEGER, block_reason TEXT);
"""

WIZARD = """; RAMAL 045
[045]
type = wizard
inbound_auth/username = 045
inbound_auth/password = senha-do-045
endpoint/callerid = Téo <045>

[011]
inbound_auth/password = senha-do-011

[012]
inbound_auth/password = senha-do-012

[9045]
inbound_auth/password = senha-do-pai
"""

SENHA = 'senha12345'


def _agora_sp(horas=0):
    return (datetime.now(TZ_SP) + timedelta(hours=horas)).strftime('%Y-%m-%d %H:%M:%S')


def _tarde():
    # dentro da janela 08:00-22:00 importada do portal antigo; datetime.now() falhava depois das 22 h (25/11/2026)
    return datetime.now(TZ_SP).replace(hour=15, minute=0, second=0, microsecond=0)


@pytest.fixture
def antigo(tmp_path):
    """SQLite no formato do portal antigo: 3 familias, 4 aparelhos (016 nunca ativado), permissoes, horarios, ligacoes."""
    caminho = tmp_path / 'telefone.db'
    c = sqlite3.connect(caminho)
    c.executescript(SCHEMA_ANTIGO)
    h = seguranca.hash_senha(SENHA)
    c.executemany('INSERT INTO users (id, email, password_hash, name, created_at) VALUES (?,?,?,?,?)', [
        (1, 'Pai045@x.com', h, 'Pai', '2026-03-05 19:40:00'),
        (2, 'mae011@x.com', h, 'Mãe', '2026-03-05 20:00:00'),
        (3, 'mae012@x.com', 'formato-estranho', 'Avó', '2026-03-16 18:00:00'),
        (4, 'ninguem@x.com', h, 'Sem aparelho', '2026-04-09 19:00:00'),
    ])
    c.executemany('INSERT INTO devices (id, registration_code, extension, child_name, user_id, created_at) VALUES (?,?,?,?,?,?)', [
        (1, 'A', '045', 'Téo', 1, '2026-03-05 19:47:11'),
        (2, 'B', '011', 'Ana e Bia', 2, '2026-03-05 20:07:13'),
        (3, 'C', '012', 'Lu', 3, '2026-03-16 18:04:17'),
        (4, 'D', '016', 'Bento', None, '2026-04-09 19:40:31'),
    ])
    c.executemany('INSERT INTO permissions (device_id, allowed_extension, created_at) VALUES (?,?,?)', [
        (1, '011', '2026-03-06 10:00:00'), (2, '045', '2026-03-06 11:00:00'),   # reciproca
        (2, '012', '2026-03-17 10:00:00'),                                      # so de um lado
        (1, '016', '2026-04-10 10:00:00'),                                      # para aparelho nunca ativado
    ])
    c.executemany('INSERT INTO schedules (device_id, day_of_week, start_time, end_time) VALUES (?,?,?,?)',
                  [(1, d, '08:00', '22:00') for d in range(7)] + [(2, 0, '25:00', '22:00')])
    c.executemany('INSERT INTO call_logs (caller_ext, callee_ext, timestamp, status, duration_seconds, block_reason) VALUES (?,?,?,?,?,?)', [
        ('045', '011', _agora_sp(-20), 'ALLOWED', 120, None),
        ('011', '045', _agora_sp(-30), 'BUSY', 0, None),
        ('045', '9045', _agora_sp(-70), 'ALLOWED', 30, None),
        ('045', '011', _agora_sp(-200 * 24), 'ALLOWED', 500, None),   # mais velha que a retencao: nao entra
    ])
    c.commit()
    c.close()
    return str(caminho)


def _importar(app, antigo, **kw):
    senhas = legado.ler_senhas_wizard(WIZARD)
    with app.engine.begin() as c:
        return legado.importar(c, app.cfg, antigo, senhas, **kw)


def _entrar_antigo(client, email):
    client.get('/sair')
    r = post(client, '/entrar', email=email, senha=SENHA)
    assert r.status_code == 302, r.data
    r = post(client, '/consentimento', aceito_termos='sim', aceito_privacidade='sim', aceito_crianca='sim')
    assert r.status_code == 302


def test_senhas_do_wizard_e_apelidos():
    assert legado.ler_senhas_wizard(WIZARD) == {'045': 'senha-do-045', '011': 'senha-do-011', '012': 'senha-do-012'}
    nunca = lambda n: False
    assert legado.apelido_de('Téo', '045', nunca) == 'teo'
    assert legado.apelido_de('Ana e Bia', '011', nunca) == 'ana_e_bia'
    assert legado.apelido_de('Lu', '012', nunca) == 'lu012'                 # curto demais: ganha o ramal
    assert legado.apelido_de('Téo', '045', lambda n: n == 'teo') == 'teo045'
    assert legado.apelido_de('', '015', nunca) == 'crianca015'
    assert legado.apelido_de('admin', '014', nunca) == 'admin014'          # proibido sozinho


def test_importa_contas_criancas_amizades_horarios_e_ligacoes(app, antigo):
    rel = _importar(app, antigo)
    assert sorted(rel['contas_criadas']) == ['mae011@x.com', 'mae012@x.com', 'pai045@x.com'] and rel['contas_reusadas'] == []
    assert [c[:2] for c in rel['criancas']] == [('011', 'ana_e_bia'), ('012', 'lu012'), ('045', 'teo')]
    assert rel['puladas'] == [] and rel['amizades_aceitas'] == 1 and rel['amizades_pendentes'] == 1
    assert rel['horarios'] == 7 and rel['chamadas'] == 3
    assert any('mae012@x.com' in a and 'esqueci' in a for a in rel['avisos'])   # hash estranho vira 'x'
    assert any('25:00' in a for a in rel['avisos'])                              # horario invalido ignorado
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
        assert ina['apelido'] == 'teo' and ina['nome'] == 'Téo' and ina['senha_sip'] == 'senha-do-045'
        assert criancas.por_id_rede(c, '016') is None                                          # nunca ativado
        assert c.execute(text("SELECT password FROM ps_auths WHERE id='045'")).scalar() == 'senha-do-045'
        ep = c.execute(text("SELECT transport, media_encryption, callerid FROM ps_endpoints WHERE id='045'")).first()
        assert ep == (None, 'no', 'teo <045>')                                               # TCP ou UDP, sem cifra
        assert criancas.cifragem(c, '045') == 'nenhuma'
        tel = telefones.atual_da_crianca(c, ina['id'])
        assert tel['modelo'] == 'legado' and tel['estado'] == 'registrado' and tel['mac'] == '' and 'ramal 045' in tel['observacao']
        assert telefones.e_legado(tel)
        mada = criancas.por_id_rede(c, '011')
        assert amizades.permitido(c, '045', '011') and amizades.permitido(c, '011', '045')
        assert c.execute(text("SELECT count(*) FROM call_logs")).scalar() == 3
        assert chamadas.decidir(c, '045', '011', _tarde()) == ('ALLOW', None)
        assert chamadas.decidir(c, '011', '012', _tarde())[0] == 'BLOCK_PERMISSION'   # pendente nao libera
        pend = c.execute(text("SELECT estado FROM amizades WHERE de_crianca_id=:a AND para_crianca_id=:b"),
                         {'a': mada['id'], 'b': criancas.por_id_rede(c, '012')['id']}).scalar()
        assert pend == 'pendente'
        assert c.execute(text("SELECT count(*) FROM horarios WHERE crianca_id=:i"), {'i': ina['id']}).scalar() == 7
        assert c.execute(text("SELECT count(*) FROM horarios WHERE crianca_id=:i"), {'i': mada['id']}).scalar() == 0
        fam = c.execute(text("SELECT papel, verificado_em, senha_hash FROM familias WHERE email='pai045@x.com'")).first()
        assert fam[0] == 'familia' and fam[1] is not None and seguranca.verificar_senha(SENHA, fam[2])
        assert c.execute(text("SELECT senha_hash FROM familias WHERE email='mae012@x.com'")).scalar() == 'x'
    assert not app.mailer.enviados                                                              # pedido pendente sem e-mail
    a = acoes(app)
    assert 'conta_importada_legado' in a and 'crianca_importada_legado' in a and 'telefone_importado_legado' in a
    assert 'importacao_legado_executada' in a


def test_rodar_de_novo_nao_duplica(app, antigo):
    _importar(app, antigo)
    rel = _importar(app, antigo)
    assert rel['contas_criadas'] == [] and len(rel['contas_reusadas']) == 3 and rel['criancas'] == []
    assert sorted(rel['puladas']) == [('011', 'já existe'), ('012', 'já existe'), ('045', 'já existe')]
    assert rel['amizades_aceitas'] == 0 and rel['amizades_pendentes'] == 0 and rel['horarios'] == 0 and rel['chamadas'] == 0
    with app.engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM criancas")).scalar() == 3
        assert c.execute(text("SELECT count(*) FROM amizades")).scalar() == 2
        assert c.execute(text("SELECT count(*) FROM call_logs")).scalar() == 3


def test_conta_que_ja_existe_aqui_recebe_a_crianca(client, app, antigo):
    cadastrar_e_entrar(client, app, email='pai045@x.com', senha='outra-senha-99')
    nova = criar_crianca(client, 'laura01')
    client.get('/sair')
    rel = _importar(app, antigo)
    assert rel['contas_reusadas'] == ['pai045@x.com'] and 'pai045@x.com' not in rel['contas_criadas']
    with app.engine.begin() as c:
        fam = c.execute(text("SELECT id, senha_hash FROM familias WHERE email='pai045@x.com'")).first()
        assert seguranca.verificar_senha('outra-senha-99', fam[1])            # senha daqui fica
        assert {x['id_rede'] for x in criancas.listar(c, fam[0])} == {'045', crianca_row(app, nova)['id_rede']}


def test_familia_antiga_entra_com_a_senha_de_sempre_e_aceita_os_termos(client, app, antigo):
    _importar(app, antigo)
    r = post(client, '/entrar', email='pai045@x.com', senha=SENHA)
    assert r.status_code == 302
    assert client.get('/').headers['Location'].endswith('/consentimento')     # termos novos: aceita no primeiro login
    post(client, '/consentimento', aceito_termos='sim', aceito_privacidade='sim', aceito_crianca='sim')
    r = client.get('/')
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
    assert r.headers['Location'].endswith(f'/crianca/{ina["id"]}/contatos')   # telefone ja conectado: vai aos amigos
    html = client.get(f'/crianca/{ina["id"]}/contatos').get_data(as_text=True)
    assert 'ana_e_bia' in html and 'discar <span class="mono">011#' in html
    html = client.get(f'/crianca/{ina["id"]}/telefone').get_data(as_text=True)
    assert 'rede antiga' in html and '045#' in html and 'Remover telefone' in html and 'Reconfigurar' not in html
    assert client.get(f'/crianca/{ina["id"]}/telefone/status.json').get_json()['legado'] is True
    assert '045' in client.get(f'/crianca/{ina["id"]}/cartao').get_data(as_text=True)
    assert client.get(f'/crianca/{ina["id"]}/historico').status_code == 200
    assert client.get(f'/crianca/{ina["id"]}/horarios').status_code == 200
    # reconfigurar nao existe para o legado (a senha gravada no aparelho e a unica que vale)
    r = post(client, f'/crianca/{ina["id"]}/telefone', acao='reconfigurar', follow_redirects=True)
    assert 'rede antiga' in r.get_data(as_text=True)
    with app.engine.begin() as c:
        assert criancas.por_id_rede(c, '045')['senha_sip'] == 'senha-do-045'


def test_crianca_nova_pede_amizade_ao_id_legado_e_liga(client, app, antigo):
    _importar(app, antigo)
    cadastrar_e_entrar(client, app, email='nova@x.com')
    cn = criar_crianca(client, 'bia02')
    r = post(client, f'/crianca/{cn}/contatos', acao='pedir', id_rede='045', follow_redirects=True)
    assert 'Pedido enviado' in r.get_data(as_text=True)
    assert any(m['para'] == 'pai045@x.com' and 'bia02' in m['assunto'] for m in app.mailer.enviados)
    _entrar_antigo(client, 'pai045@x.com')
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
        aid = c.execute(text("SELECT id FROM amizades WHERE estado='pendente' AND para_crianca_id=:i"), {'i': ina['id']}).scalar()
    post(client, f'/crianca/{ina["id"]}/contatos', acao='aceitar', amizade_id=aid)
    B = crianca_row(app, cn)
    with app.engine.begin() as c:
        assert chamadas.decidir(c, '045', B['id_rede'], _tarde()) == ('ALLOW', None)
        assert chamadas.decidir(c, B['id_rede'], '045', _tarde()) == ('ALLOW', None)
        # 9 + ID legado e o celular da propria familia (ainda sem numero cadastrado)
        assert chamadas.decidir(c, '045', '9045', _tarde())[0] == 'BLOCK_PARENT'
        assert chamadas.decidir(c, B['id_rede'], '9045', _tarde())[0] == 'BLOCK_PERMISSION'
        # 0 + ramal (grupo do v1) nao existe mais
        assert chamadas.decidir(c, '011', '0045', _tarde())[0] == 'BLOCK_UNKNOWN'
    html = client.get(f'/crianca/{ina["id"]}/contatos').get_data(as_text=True)
    assert 'bia02' in html


def test_legado_fica_fora_do_gdms_da_cifra_e_da_reconciliacao(app, antigo):
    _importar(app, antigo)
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
        assert gdms_fila.atualizar_teclas(c, ina['id']) is False
        assert gdms_fila.atualizar_linha(c, ina['id']) is False
        with pytest.raises(ErroUsuario):
            telefones.aplicar_cifragem(c, ina, 'exigida')
        tel = telefones.atual_da_crianca(c, ina['id'])
        with pytest.raises(ErroUsuario):
            telefones.reconfigurar(c, tel, 'familia', 1, 'teste')
        assert c.execute(text("SELECT count(*) FROM gdms_fila")).scalar() == 0
    # reconciliacao diaria, com a rede em modo cifrado: nenhum caso para o legado
    app.cfg.SIP_CIFRAGEM = 'exigida'
    with app.engine.begin() as c:
        r = reconciliacao.executar(c, app.cfg, gdms_macs=set())
        assert r['ramais_sem_linhas'] == 0 and r['linhas_sem_cifra'] == 0 and r['tokens_divergentes'] == 0
        assert r['estados_sem_fato'] == 0 and r['linhas_sem_crianca'] == 0 and r['gdms_faltando'] == 0
        assert c.execute(text("SELECT count(*) FROM casos")).scalar() == 0
        # ramal legado sem crianca ativa e orfao como qualquer outro
        c.execute(text("INSERT INTO ps_endpoints (id) VALUES ('099')"))
        assert reconciliacao.executar(c, app.cfg)['linhas_sem_crianca'] == 1
    # sip-cifragem todas pula as linhas legadas
    r = app.test_cli_runner().invoke(args=['sip-cifragem', 'todas', 'exigida'])
    assert r.exit_code == 0, r.output
    with app.engine.begin() as c:
        assert criancas.cifragem(c, '045') == 'nenhuma'


def test_observador_promove_legado_a_ativo_na_primeira_ligacao(app, antigo):
    _importar(app, antigo)
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
        c.execute(text("INSERT OR REPLACE INTO ps_contacts (id, uri, user_agent, via_addr, via_port, endpoint) "
                       "VALUES ('045;@x', 'sip:045@203.0.113.61:59204;transport=TCP', 'Grandstream HT802V2 1.0.5.4', '192.168.1.51', 5060, '045')"))
        sip.observar(c, app.cfg)
        tel = telefones.atual_da_crianca(c, ina['id'])
        assert tel['estado'] == 'registrado' and tel['ultimo_sip_ip'] == '203.0.113.61' and 'HT802V2' in tel['ultimo_sip_ua']
        # a ligacao importada (de ontem) e anterior ao registro aqui: nao conta. Uma nova, sim.
        c.execute(text("INSERT INTO call_logs (caller_ext, callee_ext, timestamp, status, duration_seconds) VALUES "
                       "('045', '011', :ts, 'ALLOWED', 40)"), {'ts': _agora_sp(1)})   # uma hora a frente: depois do registro
        sip.observar(c, app.cfg)
        assert telefones.atual_da_crianca(c, ina['id'])['estado'] == 'ativo'
        assert c.execute(text("SELECT count(*) FROM casos")).scalar() == 0


def test_remover_legado_abre_cadastro_de_telefone_novo(client, app, antigo):
    _importar(app, antigo)
    _entrar_antigo(client, 'pai045@x.com')
    with app.engine.begin() as c:
        ina = criancas.por_id_rede(c, '045')
    r = post(client, f'/crianca/{ina["id"]}/telefone', acao='remover', follow_redirects=True)
    html = r.get_data(as_text=True)
    assert 'Conectar o telefone' in html and 'Reativar' not in html     # o da rede antiga nao volta
    with app.engine.begin() as c:
        assert telefones.atual_da_crianca(c, ina['id']) is None
        assert c.execute(text("SELECT count(*) FROM gdms_fila")).scalar() == 0   # nada a zerar no GDMS


def test_comando_importar_legado_simula_e_grava(app, antigo, tmp_path):
    wiz = tmp_path / 'pjsip_wizard.conf'
    wiz.write_text(WIZARD)
    r = app.test_cli_runner().invoke(args=['importar-legado', antigo, str(wiz), '--simular'])
    assert r.exit_code == 0, r.output
    assert 'SIMULAÇÃO' in r.output and '045  teo  (Téo)' in r.output and 'crianças: 3' in r.output
    with app.engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM criancas")).scalar() == 0
    r = app.test_cli_runner().invoke(args=['importar-legado', antigo, str(wiz), '--dias', '2'])
    assert r.exit_code == 0, r.output
    assert 'Importação gravada' in r.output and 'ligações: 2' in r.output   # 20 h e 30 h atras; 70 h fica de fora
    with app.engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM criancas")).scalar() == 3


def test_uso_e_custos_contam_ligacoes_dos_ids_legados(app, antigo):
    from rede.servicos import uso, custos
    _importar(app, antigo)
    assert uso._tipo('045', '011') == 'crianca_crianca' and uso._tipo('045', '345678') == 'crianca_crianca'
    assert uso._tipo('045', '9045') == 'crianca_celular' and uso._tipo('11987654321', '045') == 'celular_crianca'
    assert uso._tipo('045', 'GRUPO') is None
    with app.engine.begin() as c:
        total = sum(l['tipos']['crianca_crianca']['ligacoes'] for l in uso.serie(c, 'dia', 4)['periodos'])
        assert total >= 1          # a conversa 045 -> 011 de 20 h atras entra no quadro da ONG
        assert custos._saida({'callee_ext': '9045', 'caller_ext': '045'}) and not custos._saida({'callee_ext': '011', 'caller_ext': '045'})
