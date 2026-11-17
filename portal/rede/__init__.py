"""
rede — Portal do Telefone Fixo (telefone fixo para criancas, caminho 3 / zero-touch).

create_app() monta o Flask com: banco (SQLAlchemy Core), auditoria por request,
blueprints web, comandos de linha (init-db, gdms-fila, jobs-rapidos, reconciliar,
exportar-auditoria, criar-operador).
"""

import uuid

import click
from flask import Flask, g, request, session, abort

from . import config as _config
from . import db as _db
from . import auditoria
from .email_envio import criar_mailer


# Scripts e estilos inline existem nos templates (polling, feedback de envio, horarios); por isso 'unsafe-inline'.
# Nenhum dado de usuario entra em <script> sem json.dumps, e o Jinja escapa o resto.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
       "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


def create_app(cfg=None):
    cfg = cfg or _config.Config()
    app = Flask(__name__, template_folder='templates', static_folder='static')
    app.secret_key = cfg.SECRET_KEY
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_COOKIE_SECURE'] = cfg.AMBIENTE == 'producao'
    app.config['MAX_CONTENT_LENGTH'] = 1 * 1024 * 1024
    from datetime import timedelta
    app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)   # sessao expira; renovada a cada request
    app.cfg = cfg
    app.engine = _db.criar_engine(cfg.DATABASE_URL)
    app.mailer = criar_mailer(cfg)

    # --- conexao e request_id por request ---
    @app.before_request
    def _antes():
        g.request_id = str(uuid.uuid4())
        g.ip = request.headers.get('X-Real-IP', request.remote_addr)
        g.user_agent = (request.headers.get('User-Agent') or '')[:300]
        if request.method == 'POST' and not request.path.startswith(('/p/', '/gdms/eventos/')):
            tok = session.get('_csrf_token')
            form_tok = request.form.get('_csrf_token')
            if not tok or not form_tok or tok != form_tok:
                abort(403)

    @app.after_request
    def _cabecalhos(resp):
        # Tambem definidos no nginx; aqui cobrem dev/testes e qualquer caminho que escape do proxy.
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('X-Frame-Options', 'DENY')
        resp.headers.setdefault('Referrer-Policy', 'no-referrer')
        resp.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=()')
        resp.headers.setdefault('Content-Security-Policy', CSP)
        return resp

    @app.teardown_appcontext
    def _fim(exc):
        _db.fechar_conexao(exc)

    @app.context_processor
    def _globais():
        from .seguranca import gerar_csrf_token
        def tem_outras_criancas():
            # para o link "Trocar de crianca" na faixa do ID: so aparece em familia com mais de uma
            from flask import session
            from .web.comum import conn
            from .servicos import criancas as svc_cri
            fid = session.get('familia_id')
            return bool(fid) and len(svc_cri.listar(conn(), fid)) > 1
        from .servicos.criancas import exibicao
        return {'csrf_token': gerar_csrf_token, 'cfg': cfg, 'nome_rede': cfg.NOME_REDE, 'tem_outras_criancas': tem_outras_criancas,
                'exibicao': exibicao}

    from .web import filtros
    filtros.registrar(app)

    from .web.auth import bp as bp_auth
    from .web.familia import bp as bp_familia
    from .web.provisionamento import bp as bp_prov
    from .web.admin import bp as bp_admin
    from .web.gdms_eventos import bp as bp_gdms
    app.register_blueprint(bp_gdms)
    app.register_blueprint(bp_auth)
    app.register_blueprint(bp_familia)
    app.register_blueprint(bp_prov)
    app.register_blueprint(bp_admin)

    _registrar_comandos(app)
    return app


def _registrar_comandos(app):
    from .servicos import gdms_fila, sip, reconciliacao, contas

    @app.cli.command('init-db')
    def init_db_cmd():
        """Cria as tabelas (nao recria as que ja existem)."""
        _db.init_db(app.engine)
        click.echo('tabelas criadas')

    @app.cli.command('criar-operador')
    @click.argument('email')
    @click.argument('senha')
    @click.option('--nome', default='Operador ONG')
    @click.option('--papel', default='operador', type=click.Choice(['operador', 'admin']))
    def criar_operador_cmd(email, senha, nome, papel):
        """Cria uma conta de operador/admin da ONG (ja verificada)."""
        with app.engine.begin() as conn:
            fid = contas.criar_operador(conn, email, senha, nome, papel)
        click.echo(f'operador criado: id={fid}')

    @app.cli.command('gdms-fila')
    def gdms_fila_cmd():
        """Processa a fila de cadastro no GDMS (rodar a cada minuto)."""
        with app.engine.begin() as conn:
            n = gdms_fila.processar(conn, app.cfg)
        click.echo(f'processados: {n}')

    @app.cli.command('gdms-eventos')
    def gdms_eventos_cmd():
        """Registra no GDMS a URL do webhook (SITE_URL/gdms/eventos/<segredo>) e assina os eventos da org."""
        from .servicos import gdms_eventos
        with app.engine.begin() as conn:
            cli = gdms_fila.criar_cliente(app.cfg, conn)
            cli.obter_token(app.cfg.GDMS_USERNAME, app.cfg.GDMS_PASSWORD)
            r1, r2 = gdms_eventos.registrar_assinatura(cli, app.cfg)
        click.echo(f'callback/set_url: {r1}')
        click.echo(f'subscribe/save: {r2}')

    @app.cli.command('gdms-xml')
    @click.argument('telefone_id', type=int)
    def gdms_xml_cmd(telefone_id):
        """Imprime o XML que o GDMS entregaria ao telefone (para carregar a mao na tarefa manual)."""
        from .servicos import telefones
        with app.engine.begin() as conn:
            tel = telefones.por_id(conn, telefone_id)
            if not tel:
                raise click.ClickException('telefone inexistente')
            click.echo(telefones.gerar_xml_gdms(conn, tel, app.cfg), nl=False)

    @app.cli.command('gdms-reenviar-config')
    @click.argument('telefone_id', type=int)
    def gdms_reenviar_config_cmd(telefone_id):
        """Reenvia pela API do GDMS o XML ponteiro de um telefone ja cadastrado (ex.: travas novas)."""
        from .servicos import telefones, gdms_fila
        with app.engine.begin() as conn:
            tel = telefones.por_id(conn, telefone_id)
            if not tel:
                raise click.ClickException('telefone inexistente')
            gdms_fila.reenviar_config(conn, telefone_id)
        click.echo('enfileirado; a fila do minuto envia')

    @app.cli.command('gdms-teclas')
    @click.argument('crianca_id', type=int)
    def gdms_teclas_cmd(crianca_id):
        """Reenvia pelo GDMS as teclas de discagem rapida do telefone desta crianca."""
        from .servicos import gdms_fila
        with app.engine.begin() as conn:
            ok = gdms_fila.atualizar_teclas(conn, crianca_id)
        click.echo('enfileirado; a fila do minuto envia' if ok else 'crianca sem telefone no GDMS')

    @app.cli.command('sip-cifragem')
    @click.argument('alvo')
    @click.argument('modo', type=click.Choice(['nenhuma', 'transicao', 'exigida']))
    def sip_cifragem_cmd(alvo, modo):
        """Muda a cifragem (TLS e SRTP) da linha de uma crianca (ALVO = ID de 6 digitos) ou de todas (ALVO = todas).
        A central muda na hora; o aparelho recebe os parametros novos pelo GDMS em cerca de um minuto."""
        from .servicos import criancas, telefones
        with app.engine.begin() as conn:
            if alvo == 'todas':
                # linhas da rede antiga ficam de fora: o aparelho nao recebe configuracao (doc 21)
                lista = [c for c in conn.execute(_db.criancas.select().where(_db.criancas.c.ativa.is_(True))).mappings()
                         if not telefones.e_legado(telefones.atual_da_crianca(conn, c['id']))]
            else:
                c = criancas.por_id_rede(conn, alvo)
                if not c or not c['ativa']:
                    raise click.ClickException('crianca inexistente ou inativa')
                lista = [c]
            avisados = sum(1 for c in lista if telefones.aplicar_cifragem(conn, c, modo, 'operador', 'cli'))
        click.echo(f'{len(lista)} linha(s) em modo {modo}; {avisados} aparelho(s) na fila do GDMS')

    @app.cli.command('importar-legado')
    @click.argument('banco_sqlite', type=click.Path(exists=True, dir_okay=False))
    @click.argument('pjsip_wizard', type=click.Path(exists=True, dir_okay=False))
    @click.option('--simular', is_flag=True, help='mostra o que faria e desfaz tudo')
    @click.option('--dias', default=None, type=int, help='dias de histórico de ligações (padrão: RETENCAO_CHAMADAS_DIAS)')
    def importar_legado_cmd(banco_sqlite, pjsip_wizard, simular, dias):
        """Importa a rede antiga (doc 21): contas, criancas com os ramais de 3 digitos, amizades, horarios e ligacoes.
        BANCO_SQLITE e o telefone.db do portal antigo; PJSIP_WIZARD e o pjsip_wizard.conf do Asterisk antigo (senhas SIP)."""
        from .servicos import legado
        with open(pjsip_wizard, encoding='utf-8', errors='replace') as f:
            senhas = legado.ler_senhas_wizard(f.read())
        conn = app.engine.connect()
        trans = conn.begin()
        try:
            rel = legado.importar(conn, app.cfg, banco_sqlite, senhas, dias_historico=dias, simular=simular)
            if simular:
                trans.rollback()
            else:
                trans.commit()
        except Exception:
            trans.rollback()
            raise
        finally:
            conn.close()
        click.echo(legado.resumo(rel, simular))

    @app.cli.command('jobs-rapidos')
    def jobs_rapidos_cmd():
        """Observa registros SIP e aplica timeouts (rodar a cada minuto)."""
        with app.engine.begin() as conn:
            r = sip.observar(conn, app.cfg)
            from .servicos import custos
            r['alertas_teto'] = custos.verificar_alertas(conn, app.cfg, app.mailer)
        click.echo(str(r))

    @app.cli.command('reconciliar')
    def reconciliar_cmd():
        """Reconciliacoes diarias (banco x Asterisk x GDMS x estados)."""
        gdms_macs = None
        if app.cfg.GDMS_MODO == 'real':
            try:
                with app.engine.begin() as conn:
                    cli = gdms_fila.criar_cliente(app.cfg, conn)
                    cli.obter_token(app.cfg.GDMS_USERNAME, app.cfg.GDMS_PASSWORD)
                    gdms_macs = cli.macs_da_organizacao(app.cfg.GDMS_ORG_ID)
            except Exception as e:
                click.echo(f'aviso: nao foi possivel listar o GDMS ({e}); reconciliacao GDMS x banco pulada')
        with app.engine.begin() as conn:
            r = reconciliacao.executar(conn, app.cfg, gdms_macs=gdms_macs)
            from .servicos import retencao
            r['retencao'] = retencao.aplicar(conn, app.cfg)
            r['copia_externa'] = reconciliacao.verificar_copia_externa(conn, app.cfg, app.mailer)
            r['certificado_sip'] = reconciliacao.verificar_certificado_sip(conn, app.cfg, app.mailer)
        click.echo(str(r))

    @app.cli.command('exportar-auditoria')
    @click.option('--dia', default=None, help='YYYY-MM-DD (padrao: ontem)')
    @click.option('--destino', default='/var/backups/rede-aberta/auditoria')
    def exportar_cmd(dia, destino):
        """Exporta o audit_log de um dia em CSV com SHA-256."""
        with app.engine.begin() as conn:
            r = reconciliacao.exportar_auditoria(conn, dia, destino)
        click.echo(str(r))
