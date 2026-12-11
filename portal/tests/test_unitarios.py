"""Modulos puros: ids, grandstream_xml, gdms_client (copiados do prototipo)."""

import hashlib
import json
import xml.etree.ElementTree as ET

import pytest

from rede import ids, grandstream_xml as gx, gdms_client as g, auditoria


def test_ids():
    for _ in range(100):
        assert ids.ID_RE.match(ids.gerar_id(lambda x: False))
    assert ids.formatar_id('345678') == '34 56 78'
    assert ids.validar_nick(' Jose07 ') == 'jose07'
    for ruim in ('ab', '7abc', 'ana silva', 'admin', 'ana2015', ''):
        with pytest.raises(ValueError):
            ids.validar_nick(ruim)
    assert ids.classificar_discado('01') == ('grupo', '1')
    assert ids.classificar_discado('0345678') == ('invalido', None)
    assert ids.classificar_discado('00') == ('invalido', None)
    assert ids.classificar_discado('9345678') == ('familia1', '345678')
    assert ids.classificar_discado('100') == ('servico', '100')
    assert ids.classificar_discado('045678')[0] == 'invalido'
    # ID legado (doc 21): 3 digitos comecando com 0, nunca sorteado; 9/8 na frente e o celular da familia
    assert ids.e_id('045') and ids.e_legado('045') and not ids.e_legado('345678') and not ids.e_id('67')
    assert ids.classificar_discado('045') == ('crianca', '045')
    assert ids.classificar_discado('9045') == ('familia1', '045') and ids.classificar_discado('8011') == ('familia2', '011')
    assert ids.classificar_discado('0045') == ('invalido', None) and ids.classificar_discado('167') == ('servico', '167')
    assert ids.formatar_id('045') == '045' and ids.ramal_familia('045', 1) == '9045'
    # telefones da lista (doc 20): local, DDD + numero, com 0 ou 55 na frente
    assert ids.classificar_discado('34567890') == ('externo_local', '34567890')
    assert ids.classificar_discado('987654321') == ('externo_local', '987654321')
    assert ids.classificar_discado('1134567890') == ('externo', '1134567890')
    assert ids.classificar_discado('11987654321') == ('externo', '11987654321')
    assert ids.classificar_discado('01134567890') == ('externo', '1134567890')
    assert ids.classificar_discado('011987654321') == ('externo', '11987654321')
    assert ids.classificar_discado('551134567890') == ('externo', '1134567890')
    assert ids.classificar_discado('5511987654321') == ('externo', '11987654321')
    assert ids.classificar_discado('55987654321') == ('externo', '55987654321')   # DDD 55 (Santa Maria), nao prefixo
    assert ids.classificar_discado('1234567890') == ('externo', '1234567890')     # DDD 12, fixo
    for ruim in ('12345678', '887654321', '0134567890', '9090123456789', '0011987654321', '11887654321', '112345678'):
        assert ids.classificar_discado(ruim) == ('invalido', None), ruim


def test_xml():
    pv = gx.pvalues_sip('h', '345678', 'senha-longa-123', 'a & b', 'gxp')
    pv.update(gx.pvalues_provisionamento('https://p/x?a=1&b=2'))
    raiz = ET.fromstring(gx.gerar_xml('c0:74:ad:01:02:03', pv))
    v = {e.tag: e.text for e in raiz.find('config')}
    assert v['P3'] == 'a & b' and v['P237'] == 'https://p/x?a=1&b=2' and v['P212'] == '2'
    assert v['P145'] == '0' and v['P1414'] == '0' and v['P238'] == '2' and 'P6767' not in v


def test_travas_por_modelo():
    grp = gx.pvalues_travas('senhaadmin123', 'grp')
    ht = gx.pvalues_travas('senhaadmin123', 'ht')
    assert grp['P1357'] == '3' and grp['P22373'] == '1' and grp['P196'] == gx.senha_usuario_aparelho('senhaadmin123')
    assert grp['P1565'] == '2' and grp['P8446'] == '0'   # tecla Mute em repouso nao liga o DND; DND desligado
    # teclas que a crianca aperta sem querer (11/12/2026): Mute na ligacao, Headset, Mensagem, transferencia,
    # conferencia e chamada em espera desligados; toque fixo; softkeys so o minimo, sem Hold
    assert grp['P22441'] == '1' and grp['P1312'] == '2' and grp['P22600'] == '1'
    assert grp['P1341'] == '1' and grp['P1311'] == '1' and grp['P91'] == '1'
    assert grp['P8352'] == '4' and grp['P8392'] == '1'
    assert grp['P2939'] == '1' and grp['P8348'] == '' and grp['P2923'] == '1' and grp['P2928'] == 'EndCall'
    assert not any('Hold' in grp[p] or 'Transfer' in grp[p] or 'Conf' in grp[p] for p in gx.TRAVAS_TECLAS_GRP)
    fab = gx.pvalues_fabrica('grp')
    assert all(fab[p] == f for p, (_, f) in gx.TRAVAS_TECLAS_GRP.items()) and fab['P8392'] == '0'
    assert 'Custom-Hold' in fab['P2928'] and 'P91' not in gx.pvalues_fabrica('ht')
    assert ht == {'P2': 'senhaadmin123', 'P1650': '0', 'P276': '1'}   # HT80x: sem teclado, so admin/web/ssh
    assert gx.pvalues_provisionamento('http://p/', modelo='ht')['P6767'] == '1'
    assert gx.nome_arquivo('C0:74:AD:01:02:03') == 'cfgc074ad010203.xml'


def test_gdms_assinatura_e_redacao():
    assert g.hash_senha('abc') == hashlib.sha256(hashlib.md5(b'abc').hexdigest().encode()).hexdigest()
    base = g.montar_base_assinatura('T', 'C', 'S', '1', '[]')
    assert base == '&access_token=T&client_id=C&client_secret=S&timestamp=1&' + hashlib.sha256(b'[]').hexdigest() + '&'
    assert g.mac_para_gdms('c074ad010203') == 'C0:74:AD:01:02:03'
    with pytest.raises(ValueError):
        g.corpo_device_add('C074AD010203', 'SN12345678', 'ana silva', 1, 2)
    assert 'siteId' not in g.corpo_device_add('C074AD010203', 'SN12345678', '345678', 0, 2)[0]
    assert g.resultado_device_add({'retCode': 0, 'data': {'success': 1, 'failure': 0}}) == ('ok', None)
    assert g.resultado_device_add({'retCode': 0, 'data': {'success': 0, 'failure': 1, 'errorDeviceList': [{'errorMsg': '30007'}]}}) == ('ja_na_organizacao', '30007')
    assert g.resultado_device_add({'retCode': 40003, 'msg': 'bad signature'})[0] == 'temporario'
    r = auditoria.redigir({'senha_sip': 'x', 'token': 'y', 'ok': {'client_secret': 'z', 'mac': 'm'}})
    assert r == {'senha_sip': '***', 'token': '***', 'ok': {'client_secret': '***', 'mac': 'm'}}


def test_mac_troca_letras_parecidas():
    assert gx.normalizar_mac('c074adla2b3c') == 'C074AD1A2B3C'      # l -> 1
    assert gx.normalizar_mac('C0:74:AD:1A:2B:3C') == 'C074AD1A2B3C'
    assert gx.normalizar_mac('OO:OB:82:AA:BB:CC') == '000B82AABBCC'
    assert gx.normalizar_mac('c074ad0I23S6') == 'C074AD012356'      # I -> 1, S -> 5
    with pytest.raises(ValueError):
        gx.normalizar_mac('EC74D7774')


def test_variantes_serial():
    from rede.servicos import telefones as svc
    assert svc.variantes_serial('35103ZC1D2') == []                       # sem O/I: nada a tentar
    assert svc.variantes_serial('351O3ZC1D2') == ['35103ZC1D2']
    v = svc.variantes_serial('3510IZCOD2')
    assert v == ['35101ZC0D2', '35101ZCOD2', '3510IZC0D2']                # todas trocadas primeiro
    assert len(svc.variantes_serial('OOOOOOOOII')) == 16                  # limite


def test_pvalues_teclas():
    pv = gx.pvalues_teclas([('beto', '234567')])
    assert pv['P1365'] == '0' and pv['P1467'] == 'beto' and pv['P1468'] == '234567'   # VPK 2 = discagem rapida
    assert pv['P23800'] == '-1' and pv['P23803'] == ''                                  # dinamicas vazias
    assert gx.pvalues_teclas([]) ['P1365'] == '31'                                        # sem amigos: VPK 2 volta a linha
    assert gx.pvalues_teclas([('a', '1')], 'ht') == {}
    tres = gx.pvalues_teclas([('a', '234567'), ('b', '345678'), ('c', '456789'), ('d', '567890')])
    assert tres['P23807'] == '456789' and '567890' not in tres.values()



def test_pvalues_linha_e_cifragem():
    sem = {'P2311': '0', 'P2367': '0'}
    assert gx.pvalues_linha('h') == {'P47': 'h', 'P130': '1', 'P2329': '0', 'P183': '0', **sem}
    assert gx.pvalues_linha('h', 'transicao') == {'P47': 'h:5061', 'P130': '2', 'P2329': '0', 'P183': '1', **sem}
    assert gx.pvalues_linha('h', 'exigida', 5071) == {'P47': 'h:5071', 'P130': '2', 'P2329': '0', 'P183': '2', **sem}
    # conferencia do certificado: o aparelho aponta para o nome e confere cadeia e nome; sem TLS nao ha o que conferir
    assert gx.pvalues_linha('1.2.3.4', 'exigida', nome_certificado='rede.teste') == {
        'P47': 'rede.teste:5061', 'P130': '2', 'P2329': '0', 'P183': '2', 'P2311': '1', 'P2367': '1'}
    assert gx.pvalues_linha('1.2.3.4', 'nenhuma', nome_certificado='rede.teste') == {
        'P47': '1.2.3.4', 'P130': '1', 'P2329': '0', 'P183': '0', **sem}
    pv = gx.pvalues_sip('h', '345678', 'senha-longa-123', 'ana', 'grp', cifragem='exigida')
    assert pv['P130'] == '2' and pv['P183'] == '2' and pv['P47'] == 'h:5061'
    import pytest
    with pytest.raises(ValueError):
        gx.pvalues_linha('h', 'talvez')
    fab = gx.pvalues_fabrica('grp')
    assert fab['P130'] == '0' and fab['P183'] == '0' and fab['P2311'] == '0' and fab['P2367'] == '0'


def test_pvalues_relogio_sem_horario_de_verao():
    # o sinal do formato POSIX e invertido: UTC-3 vira 'UTC+3'
    assert gx.pvalues_relogio('America/Sao_Paulo') == {'P64': 'customize', 'P246': 'UTC+3', 'P143': '0', 'P122': '1', 'P102': '2'}
    assert gx.pvalues_relogio('America/Manaus')['P246'] == 'UTC+4'
    assert gx.pvalues_relogio('Asia/Kolkata')['P246'] == 'UTC-5:30'
    # com horario de verao vao as regras POSIX das duas transicoes (sinal invertido; hora omitida = 2h)
    assert gx.pvalues_relogio('Europe/Lisbon')['P246'] == 'WET+0WEST-1,M3.5.0/1,M10.5.0'
    assert gx.posix_tz('America/New_York') == 'EST+5EDT+4,M3.2.0,M11.1.0'
    assert gx.posix_tz('Europe/Berlin') == 'CET-1CEST-2,M3.5.0,M10.5.0/3'
    assert gx.posix_tz('Australia/Sydney') == 'AEST-10AEDT-11,M10.1.0,M4.1.0/3'
    assert gx.posix_tz('America/Santiago').startswith('STD+4DST+3,')   # abreviatura numerica ('-04') vira STD/DST
    fab = gx.pvalues_fabrica('grp')
    assert fab['P64'] == 'auto' and 'P64' not in gx.pvalues_fabrica('ht')


def test_pvalues_visor_apaga_em_repouso_e_fabrica_desfaz():
    v = gx.pvalues_visor()
    assert v == {'P334': '8', 'P335': '0', 'P8356': '1', 'P351': '2'}
    fab = gx.pvalues_fabrica('grp')
    assert fab['P335'] == '1' and fab['P351'] == '0' and 'P335' not in gx.pvalues_fabrica('ht')
