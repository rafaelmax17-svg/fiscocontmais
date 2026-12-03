# -*- coding: utf-8 -*-
"""Pedido de Inutilização de Número de NF-e / NFC-e (NFeInutilizacao 4.00) — Inutilizadas × Domínio.

Ajuste SINIEF 07/2005, cláusula décima quarta: o contribuinte pede a inutilização dos números não utilizados, na quebra de
sequência, até o 10º dia do mês seguinte. O pedido é assinado com o certificado da PRÓPRIA empresa emitente (e-CNPJ).

Autorizador: Rondônia (cUF 11) usa a SEFAZ Virtual do RS (SVRS) para NF-e e para NFC-e. Outras UF ainda não estão
ligadas aqui (o sistema só libera a inutilização quando confere o número nas saídas baixadas da SEFIN-RO).

Leiaute (MOC 7.0, inutNFe 4.00): infInut Id = "ID" + cUF(2) + ano(2) + CNPJ(14) + mod(2) + série(3) + nNFIni(9) + nNFFin(9);
tpAmb, xServ INUTILIZAR, cUF, ano, CNPJ, mod, serie, nNFIni, nNFFin, xJust (15 a 255 caracteres). Resposta retInutNFe:
cStat 102 = inutilização homologada (nProt, dhRecbto). Assinatura XMLDSig enveloped (RSA-SHA1, C14N), como nos eventos.
Grava o ProcInutNFe (pedido + resposta) para guardar junto com a empresa.
"""
import json
import re
import unicodedata

import manifestacao as mf
import nfe_chave as nc

NS = 'http://www.portalfiscal.inf.br/nfe'
WSDL = 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeInutilizacao4'
URL = {('11', '55'): 'https://nfe.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
       ('11', '65'): 'https://nfce.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx'}


def _limpa(s):
    s = unicodedata.normalize('NFKD', str(s or '')).encode('ascii', 'ignore').decode()
    s = re.sub(r'[<>&"\']', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()[:255]


def montar(cuf, ano, cnpj, mod, serie, ini, fim, just):
    """-> (Id, infInut na forma canônica, sem o namespace herdado)."""
    cnpj = re.sub(r'\D', '', cnpj)
    ano = f'{int(ano) % 100:02d}'
    id_ = f'ID{cuf}{ano}{cnpj}{mod}{int(serie):03d}{int(ini):09d}{int(fim):09d}'
    inf = (f'<infInut Id="{id_}"><tpAmb>1</tpAmb><xServ>INUTILIZAR</xServ><cUF>{cuf}</cUF><ano>{ano}</ano>'
           f'<CNPJ>{cnpj}</CNPJ><mod>{mod}</mod><serie>{int(serie)}</serie><nNFIni>{int(ini)}</nNFIni><nNFFin>{int(fim)}</nNFFin>'
           f'<xJust>{_limpa(just)}</xJust></infInut>')
    return id_, inf


def inutilizar(cert_pem, key_pem, pfx, senha, cnpj, mod, serie, ini, fim, ano, just, cuf='11'):
    mod, cuf = str(mod), str(cuf)
    if (cuf, mod) not in URL:
        return {'ok': False, 'erro': 'Inutilização pelo sistema só para empresas de Rondônia (NF-e e NFC-e).'}
    if int(ini) <= 0 or int(fim) < int(ini):
        return {'ok': False, 'erro': 'Faixa de numeração inválida.'}
    j = _limpa(just)
    if len(j) < 15:
        return {'ok': False, 'erro': 'A justificativa precisa ter pelo menos 15 caracteres.'}
    chave, cert_b64 = nc._carrega_pfx(pfx, senha)
    id_, inf = montar(cuf, ano, cnpj, mod, serie, ini, fim, j)
    # digest sobre o infInut canônico (com o namespace do pai), igual aos eventos
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    import base64
    import hashlib
    canon = inf.replace('<infInut ', f'<infInut xmlns="{NS}" ', 1)
    digest = base64.b64encode(hashlib.sha1(canon.encode('utf-8')).digest()).decode('ascii')
    si = (f'<SignedInfo><CanonicalizationMethod Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"></CanonicalizationMethod>'
          f'<SignatureMethod Algorithm="http://www.w3.org/2000/09/xmldsig#rsa-sha1"></SignatureMethod>'
          f'<Reference URI="#{id_}"><Transforms><Transform Algorithm="http://www.w3.org/2000/09/xmldsig#enveloped-signature"></Transform>'
          f'<Transform Algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"></Transform></Transforms>'
          f'<DigestMethod Algorithm="http://www.w3.org/2000/09/xmldsig#sha1"></DigestMethod><DigestValue>{digest}</DigestValue></Reference></SignedInfo>')
    canon_si = si.replace('<SignedInfo>', '<SignedInfo xmlns="http://www.w3.org/2000/09/xmldsig#">', 1)
    valor = base64.b64encode(chave.sign(canon_si.encode('utf-8'), padding.PKCS1v15(), hashes.SHA1())).decode('ascii')
    assin = (f'<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">{si}<SignatureValue>{valor}</SignatureValue>'
             f'<KeyInfo><X509Data><X509Certificate>{cert_b64}</X509Certificate></X509Data></KeyInfo></Signature>')
    pedido = f'<inutNFe xmlns="{NS}" versao="4.00">{inf}{assin}</inutNFe>'
    sess = mf.sessao(cert_pem, key_pem)
    try:
        xml = mf._soap(sess, URL[(cuf, mod)], WSDL, pedido, 'nfeInutilizacaoNF', timeout=60)
    except Exception as e:
        return {'ok': False, 'erro': 'A resposta da SEFAZ não chegou (' + mf._erro_legivel(e) + '). Antes de tentar de novo, consulte o '
                                     'portal de inutilização: se o pedido chegou a ser processado, o protocolo aparece lá.'}
    ret = (mf._blocos(xml, 'retInutNFe') or [''])[0]
    cst, mot = mf._txt(ret or xml, 'cStat'), mf._txt(ret or xml, 'xMotivo')
    prot, dh = mf._txt(ret, 'nProt'), mf._txt(ret, 'dhRecbto')
    proc = ''
    if ret:
        corpo_ret = re.sub(r'^<(?:\w+:)?retInutNFe\b', '<retInutNFe', ret)
        proc = (f'<?xml version="1.0" encoding="UTF-8"?><ProcInutNFe xmlns="{NS}" versao="4.00">{pedido}{corpo_ret}</ProcInutNFe>')
    return {'ok': cst == '102', 'cstat': cst, 'motivo': mot, 'protocolo': prot, 'data': dh, 'id': id_, 'proc': proc}


def main_cli(argv):
    """inutilizar-nfe PFX --senha S --entrada pedido.json --json saida.json
    pedido: {cnpj, mod, serie, ini, fim, ano, just, cuf}"""
    from fiscal_core import _extrair_cert_chave_temp
    import shutil

    def opt(n, d=None):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else d
    saida = opt('--json', 'inutilizar.json')
    try:
        with open(opt('--entrada'), encoding='utf-8') as fh:
            p = json.load(fh)
        pfx, senha = argv[0], opt('--senha', '')
        cert_pem, key_pem, tmp = _extrair_cert_chave_temp(pfx, senha)
        try:
            res = inutilizar(cert_pem, key_pem, pfx, senha, p['cnpj'], p['mod'], p['serie'], p['ini'], p['fim'], p['ano'],
                             p.get('just') or 'Quebra de sequencia', p.get('cuf', '11'))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception as e:
        res = {'ok': False, 'erro': f'Falha ao montar o pedido: {e}'}
    with open(saida, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False)
    return 0
