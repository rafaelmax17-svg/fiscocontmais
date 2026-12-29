#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FiscoCont+ — Núcleo Fiscal
- Lê o SPED Fiscal (.txt, EFD ICMS/IPI) e monta os dados de apuração/CFOP/rankings.
- Lê XMLs de NF-e de entrada e concilia com o SPED (registro C100) pela chave de 44 dígitos.
- Gera dois relatórios HTML (animados, autocontidos):
    * Dashboard do cliente (apuração ICMS).
    * Conferência NF-e Entradas × SPED (uso interno).

CLI:
  fiscal_core.py sped ARQ.txt --json saida.json
  fiscal_core.py sped ARQ.txt --dashboard-html saida.html
  fiscal_core.py conferencia ARQ.txt --xmls PASTA_OU_ARQS --json saida.json
  fiscal_core.py conferencia ARQ.txt --xmls PASTA_OU_ARQS --html saida.html
"""
import sys, os, re, json, glob, base64, math, html as _html, zipfile, tempfile, shutil
import pdfplumber

# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def _nome_exibicao(path):
    """Nome do arquivo pra exibição — trata o caminho virtual de dentro de
    zip ("zip::interno") separadamente, senão o basename ficava inconsistente
    conforme o XML tinha ou não subpasta dentro do zip."""
    if '::' in path:
        return os.path.basename(path.split('::', 1)[1])
    return os.path.basename(path)


_ZIPS_ABERTOS = {}   # caminho do .zip -> ZipFile já aberto (ver _read_text)


def _read_text(path):
    # Se o caminho aponta pra dentro de um .zip (marcado com "::", ver
    # `coletar_xmls`), lê direto da memória sem nunca extrair o XML pro
    # disco — evita que o antivírus do Windows escaneie cada arquivinho
    # solto, que era o gargalo real em volumes grandes.
    if '::' in path:
        caminho_zip, nome_interno = path.split('::', 1)
        # O .zip fica ABERTO e é reaproveitado: reabrir a cada XML relia o índice inteiro do zip
        # (dezenas de milhares de entradas) uma vez por nota — custo quadrático que fazia zips
        # grandes (> ~50 MB, 25 mil+ notas) passarem de 45 min e estourarem o tempo limite.
        z = _ZIPS_ABERTOS.get(caminho_zip)
        if z is None:
            z = _ZIPS_ABERTOS[caminho_zip] = zipfile.ZipFile(caminho_zip)
        raw = z.read(nome_interno)
    else:
        raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'utf-8', 'latin-1'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('latin-1', 'replace')

_TIPO_E111 = {'0': 'Outros débitos', '1': 'Estorno de créditos', '2': 'Outros créditos',
              '3': 'Estorno de débitos', '4': 'Dedução', '5': 'Débito especial'}


def _num(s):
    s = (s or '').strip()
    if not s:
        return 0.0
    try:
        return float(s.replace('.', '').replace(',', '.'))
    except ValueError:
        return 0.0

def _brl(v):
    return f'{(v or 0):,.2f}'.replace(',', '§').replace('.', ',').replace('§', '.')

def _brl0(v):
    return f'{(v or 0):,.0f}'.replace(',', '.')

def _esc(s):
    return _html.escape('' if s is None else str(s))

def _campo(bloco, tag):
    m = re.search(rf'<{tag}>(.*?)</{tag}>', bloco or '', re.S)
    return m.group(1).strip() if m else ''

def _emissao_nfse(texto):
    """Data de EMISSÃO da NFS-e (AAAA-MM-DD), lida de dentro do XML: o processamento da NFS-e (dhProc);
    se faltar, a emissão da DPS (dhEmi). NÃO é a competência (dCompet): uma nota emitida em setembro
    pode ter competência de agosto, e quem manda no período é a emissão."""
    for tag in ('dhProc', 'dhEmi'):
        m = re.search(rf'<{tag}>(\d{{4}}-\d{{2}}-\d{{2}})', texto or '')
        if m:
            return m.group(1)
    return ''


def _data_da_nota(xml_texto, item=None):
    """Data que decide o período (e a pasta) de uma NFS-e baixada: a emissão que está no XML — a mesma regra
    do relatório. Só se o XML não trouxer data cai para a DataHoraGeracao da Receita."""
    from datetime import datetime as _d
    for bruto in (_emissao_nfse(xml_texto), ((item or {}).get('DataHoraGeracao') or '')[:10]):
        if bruto:
            try:
                return _d.strptime(bruto, '%Y-%m-%d').date()
            except ValueError:
                continue
    return None


def _fmt_emissao_nfse(n):
    """Emissão em dd/mm/aaaa; se a competência for de outro mês, mostra embaixo (pequena) para conferência."""
    e = (n.get('emissao') or '')[:10]
    c = (n.get('competencia') or '')[:10]
    ok = re.match(r'\d{4}-\d{2}-\d{2}$', e)
    dd = f'{e[8:10]}/{e[5:7]}/{e[:4]}' if ok else (e or '—')
    if ok and re.match(r'\d{4}-\d{2}-\d{2}$', c) and c[:7] != e[:7]:
        return (f'{_esc(dd)}<br><span style="font-size:10px;color:var(--ink2)" title="Competência informada na nota">'
                f'comp. {c[5:7]}/{c[:4]}</span>')
    return _esc(dd)


def _numx(s):
    """Converte float no formato de XML (ponto decimal) — diferente de
    _num(), que é pra formato SPED (vírgula decimal)."""
    try:
        return float((s or '0').strip() or 0)
    except ValueError:
        return 0.0

def _fmt_cnpj(c):
    c = re.sub(r'\D', '', c or '')
    if len(c) != 14:
        return c
    return f'{c[0:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:14]}'

def _dt(s):
    s = (s or '').strip()
    return f'{s[0:2]}/{s[2:4]}/{s[4:8]}' if len(s) == 8 else s

_ENTRADA_CFOP = ('1', '2', '3')
_SAIDA_CFOP = ('5', '6', '7')

# --- Classificação de CFOP para Faturamento e VAF -------------------------- #
# Vendas (receita) — saídas de comercialização/produção/combustível e serviço.
_CFOP_VENDA = {
    '5101', '5102', '5103', '5104', '5105', '5106', '5109', '5110', '5111', '5112',
    '5113', '5114', '5115', '5116', '5117', '5118', '5119', '5120', '5122', '5123',
    '5124', '5125', '5401', '5402', '5403', '5405', '5651', '5652', '5653', '5654',
    '5655', '5656', '5667', '5933',
    '6101', '6102', '6103', '6104', '6105', '6106', '6107', '6108', '6109', '6110',
    '6111', '6112', '6113', '6114', '6115', '6116', '6117', '6118', '6119', '6120',
    '6122', '6123', '6124', '6125', '6401', '6403', '6404', '6651', '6652', '6653',
    '6654', '6655', '6656', '6667', '6933',
    '7101', '7102', '7105', '7106', '7127', '7651', '7667',
}
# Devoluções de venda (entram como entrada) — abatem as vendas
_CFOP_DEV_VENDA = {
    '1201', '1202', '1203', '1204', '1410', '1411', '1660', '1661', '1662',
    '2201', '2202', '2203', '2204', '2410', '2411', '2660', '2661', '2662',
}
# Compras de mercadoria/insumo/combustível PARA COMERCIALIZAÇÃO/INDUSTRIALIZAÇÃO
_CFOP_COMPRA_VAF = {
    '1101', '1102', '1111', '1113', '1116', '1117', '1118', '1121', '1122',
    '1401', '1403', '1651', '1652',
    '2101', '2102', '2111', '2113', '2116', '2117', '2118', '2121', '2122',
    '2401', '2403', '2651', '2652',
}
# Devoluções de compra (saem como saída) — abatem as compras
_CFOP_DEV_COMPRA = {'5201', '5202', '5210', '5410', '5411', '6201', '6202', '6210', '6410', '6411'}
# Uso e consumo / imobilizado — FORA do VAF
# 1407/2407 = "compra de mercadoria PARA USO OU CONSUMO sujeita a ST" — é uso/consumo,
# nunca revenda (confirmado em múltiplas fontes; o nome do próprio CFOP já diz isso).
_CFOP_USO_CONSUMO = {'1556', '2556', '1653', '2653', '1557', '2557', '1407', '2407'}
_CFOP_IMOBILIZADO = {'1551', '2551', '1552', '2552', '1406', '1604'}

def _faixa(a, b):
    return {str(x) for x in range(a, b + 1)}


# VAF de Rondônia — Decreto 11.908/2005, art. 8º, § 3º (redação do Decreto 22.533/2018, efeitos desde 01/01/2017):
# VALOR ADICIONADO = ΣVS − ΣVE (+ VPP + VAINF + VDE + VTA, anuais e fora da EFD). ΣVS/ΣVE = valor das operações de
# saída/entrada dos Blocos C e D da EFD, exceto os CFOPs abaixo. Tudo o que não está na lista entra (inclusive
# transferências, devoluções e baixa de estoque).
_VAF_RO_EXCL_SAIDA = (
    _faixa(5412, 5415) | {'5504', '5505'} | _faixa(5551, 5557) | {'5601', '5602', '5603', '5605', '5606', '5657'}
    | _faixa(5663, 5666) | _faixa(5901, 5926) | {'5929'} | _faixa(5931, 5933) | {'5949'}
    | _faixa(6412, 6415) | {'6504', '6505'} | _faixa(6551, 6557) | {'6603', '6657'} | _faixa(6663, 6666)
    | _faixa(6901, 6925) | {'6929'} | _faixa(6931, 6933) | {'6949', '7551', '7553', '7556', '7930', '7949'})
_VAF_RO_EXCL_ENTRADA = (
    {'1128', '1406', '1407', '1414', '1415', '1505', '1506'} | _faixa(1551, 1557) | _faixa(1601, 1605) | {'1653'}
    | _faixa(1662, 1664) | _faixa(1901, 1926) | _faixa(1931, 1933) | {'1949'}
    | {'2128', '2406', '2407', '2414', '2415', '2505', '2506'} | _faixa(2551, 2557) | {'2603', '2653'}
    | _faixa(2662, 2664) | _faixa(2901, 2925) | _faixa(2931, 2933) | {'2949'}
    | {'3128', '3551', '3553', '3556', '3653', '3930', '3949'})
_CFOP_TRANSF = {'151', '152', '153', '408', '409', '552', '557', '658', '659'}


def _classe_cfop(c):
    if c in _CFOP_VENDA: return 'venda'
    if c in _CFOP_DEV_VENDA: return 'dev_venda'
    if c in _CFOP_DEV_COMPRA: return 'dev_compra'
    if c in _CFOP_USO_CONSUMO: return 'uso_consumo'
    if c in _CFOP_IMOBILIZADO: return 'imobilizado'
    if c in _CFOP_COMPRA_VAF: return 'compra'
    first = c[0] if c else ''
    if first in _SAIDA_CFOP: return 'outra_saida'
    if first in _ENTRADA_CFOP: return 'outra_entrada'
    return 'outro'

_CFOP_DESC = {
    '1101': 'Compra p/ industrialização', '1102': 'Compra p/ comercialização',
    '1401': 'Compra p/ comerc. · ST', '1403': 'Compra comerc. c/ ret. ST',
    '1407': 'Compra p/ industr. · ST', '1556': 'Compra material uso/consumo',
    '1653': 'Combustível uso e consumo', '2101': 'Compra industr. (outra UF)',
    '2102': 'Compra comerc. (outra UF)', '2403': 'Compra comerc. ST (outra UF)',
    '5101': 'Venda de produção', '5102': 'Venda de mercadoria',
    '5405': 'Venda merc. c/ ST (subst.)', '5403': 'Venda merc. c/ ST (subst.)',
    '6101': 'Venda de produção (outra UF)', '6102': 'Venda de mercadoria (outra UF)',
    '5405 ': 'Venda merc. c/ ST',
}

def _cfop_desc(c):
    return _CFOP_DESC.get(c, 'CFOP ' + c)

# Tabela oficial de motivos de desoneração do ICMS (campo motDesICMS da NF-e)
_MOT_DESON = {
    '1': 'Táxi', '3': 'Produtor agropecuário', '4': 'Frotista/locadora',
    '5': 'Diplomático/consular', '6': 'Utilitários/motocicletas · Amazônia Ocidental',
    '7': 'SUFRAMA', '8': 'Venda a órgão público', '9': 'Outros',
    '10': 'Deficiente condutor', '11': 'Deficiente não condutor',
    '12': 'Órgão de fomento agropecuário', '13': 'Substituição tributária',
    '14': 'ICMS diferido', '15': 'Uso na agropecuária', '16': 'Recicláveis', '90': 'Outros',
}

def _mot_deson_desc(c):
    return _MOT_DESON.get(c, f'Motivo {c}')

# --------------------------------------------------------------------------- #
# Parser do SPED Fiscal
# --------------------------------------------------------------------------- #
def parse_sped(path):
    txt = _read_text(path)
    empresa = {}
    participantes = {}   # COD_PART -> {nome, cnpj}
    produtos = {}        # COD_ITEM -> descr
    ncm_por_item = {}    # COD_ITEM -> NCM (p/ Auditor de Classificação Fiscal)
    entradas = {}        # CHV -> {num, serie, cod_part, vl, dt, fornecedor}
    saidas_idx = {}       # CHV -> {num, serie, cod_part, vl, dt, cliente} (só NF-e/NFC-e de saída, C100 ind_oper=1)
    saidas_total = 0.0
    entradas_total = 0.0
    dev_venda = 0.0
    dev_compra = 0.0
    cfop = {}            # cfop -> {valor, docs:set, tipo}
    apur = {}
    ajustes = []
    forn_val = {}        # cod_part -> soma entradas
    prod_val = {}        # cod_item -> soma (entradas)
    cfop_por_chave = {}  # chave -> {cfop: valor} (do C170, item a item)
    cst_por_chave = {}   # chave -> {cst_2digitos: valor} (do C170, item a item)
    itens_c170 = []      # lista bruta de itens de entrada (p/ Auditor de Classificação Fiscal)
    documentos = []      # lista de documentos de ENTRADA (NF-e / CT-e / NF3-e)
    cfop_c190_por_chave = {}  # chave -> [(cfop, valor_operacao), ...] — entrada E saída, p/ Remessa×Retorno

    def _g(i):
        return f[i] if i < len(f) else ''

    cur = None           # C100 atual: (tipo, chave, cod_part, doc_key)
    aj_doc = {}          # ajustes dos documentos (C197/D197 e similares) por código -> {valor, desc, n}
    sit_doc = ''
    for ln in txt.splitlines():
        if not ln or ln[0] != '|':
            continue
        f = ln.split('|')
        reg = f[1] if len(f) > 1 else ''

        # Ajustes lançados nas notas (Tabela 5.3, Guia Prático): 3º caractere 3/4/5 = débito (E110 campo 03),
        # 0/1/2 = crédito (E110 campo 07); só ICMS próprio (4º caractere 0, 3..8); cancelados/extemporâneos fora.
        if reg in ('C100', 'D100'):
            sit_doc = _g(6)
        elif reg in ('C500', 'C800', 'D700'):
            sit_doc = _g(5)
        elif reg in ('C197', 'C597', 'C857', 'C897', 'D197', 'D737'):
            cod = _g(2).strip()
            v = _num(_g(7))
            if (v and len(cod) >= 4 and cod[2] in '012345' and cod[3] in '0345678'
                    and sit_doc not in ('01', '07', '10', '02', '03', '04', '05')):
                x = aj_doc.setdefault(cod, {'valor': 0.0, 'desc': '', 'n': 0})
                x['valor'] += v
                x['n'] += 1
                if not x['desc'] and _g(3).strip():
                    x['desc'] = _g(3).strip()

        if reg == '0000':
            empresa = {
                'cod_fin': f[3].strip(),   # 0 = original, 1 = substituto (retificador)
                'periodo_ini': _dt(f[4]), 'periodo_fim': _dt(f[5]),
                'periodo': f'{_dt(f[4])} a {_dt(f[5])}',
                'empresa': f[6].strip(), 'cnpj': f[7].strip(), 'uf': f[9].strip(),
                'ie': f[10].strip(),
            }
        elif reg == '0150':
            participantes[f[2]] = {'nome': f[3].strip(), 'cnpj': (f[5] or f[6] or '').strip()}
        elif reg == '0200':
            produtos[f[2]] = f[3].strip()
            if len(f) > 8 and f[8].strip():
                ncm_por_item[f[2]] = f[8].strip()
        elif reg == 'C100':
            ind_oper = f[2]           # 0=entrada, 1=saída
            cod_mod = f[5]
            ser = f[7]
            num = f[8]
            chv = f[9].strip()
            vl = _num(f[12])
            cod_part = f[4]
            tipo = 'entrada' if ind_oper == '0' else 'saida'
            doc_key = chv or f'{cod_mod}-{ser}-{num}-{cod_part}'
            cur = (tipo, chv, cod_part, doc_key)
            if tipo == 'entrada':
                entradas_total += vl
                if chv:
                    entradas[chv] = {
                        'num': num, 'serie': ser, 'cod_part': cod_part, 'vl': vl,
                        'dt': _dt(f[10]), 'modelo': cod_mod,
                        'fornecedor': participantes.get(cod_part, {}).get('nome', cod_part),
                    }
                if cod_mod in ('55', '01', '1B', '04'):
                    documentos.append({
                        'tipo': 'NF-e', 'ordem': 1, 'data': _dt(f[10]), 'chave': chv,
                        'num': num, 'valor': vl,
                        'icms': _num(_g(22)),
                        'fornecedor': participantes.get(cod_part, {}).get('nome', cod_part),
                    })
                forn_val[cod_part] = forn_val.get(cod_part, 0.0) + vl
            else:
                saidas_total += vl
                if chv:
                    saidas_idx[chv] = {
                        'num': num, 'serie': ser, 'cod_part': cod_part, 'vl': vl,
                        'dt': _dt(f[10]), 'modelo': cod_mod,
                        'cliente': participantes.get(cod_part, {}).get('nome', cod_part),
                    }
        elif reg == 'C170':
            # item pertence ao C100 atual; soma só p/ entradas (ranking de compras)
            if cur and cur[0] == 'entrada':
                cod_item = f[3]
                vlit = _num(f[7])
                prod_val[cod_item] = prod_val.get(cod_item, 0.0) + vlit
                cfop_item = f[11].strip() if len(f) > 11 else ''
                cst_raw = f[10].strip() if len(f) > 10 else ''
                cst_item = cst_raw[-2:] if len(cst_raw) >= 2 else cst_raw  # campo vem "Origem+CST" (3 díg.)
                chv_atual = cur[1]
                if chv_atual and cfop_item:
                    dch = cfop_por_chave.setdefault(chv_atual, {})
                    dch[cfop_item] = dch.get(cfop_item, 0.0) + vlit
                if chv_atual and cst_item:
                    dcst = cst_por_chave.setdefault(chv_atual, {})
                    dcst[cst_item] = dcst.get(cst_item, 0.0) + vlit
                if chv_atual and cod_item and cfop_item:
                    itens_c170.append({
                        'cod_item': cod_item, 'cfop': cfop_item, 'cst': cst_item,
                        'valor': vlit, 'chave': chv_atual,
                    })
        elif reg == 'C190':
            c = f[3].strip()
            vlop = _num(f[5])
            if not c:
                continue
            d = cfop.setdefault(c, {'valor': 0.0, 'docs': set(), 'tipo': None})
            d['valor'] += vlop
            if cur:
                d['docs'].add(cur[3])
                if cur[1]:  # chave da nota atual — p/ Remessa×Retorno (funciona com ou sem C170 detalhado)
                    cfop_c190_por_chave.setdefault(cur[1], []).append((c, vlop))
            first = c[0] if c else ''
            d['tipo'] = 'entrada' if first in _ENTRADA_CFOP else ('saida' if first in _SAIDA_CFOP else 'outro')
        elif reg == 'D100':
            ind_oper = _g(2); cod_mod = _g(5)
            chv = _g(10).strip()
            cur = ('entrada' if ind_oper == '0' else 'saida', chv, _g(4),
                   chv or f'{cod_mod}-{_g(7)}-{_g(9)}-{_g(4)}')
            if ind_oper == '0':
                entradas_total += _num(_g(15))
                documentos.append({
                    'tipo': 'CT-e', 'ordem': 2, 'data': _dt(_g(11)), 'chave': chv,
                    'num': _g(9), 'valor': _num(_g(15)), 'icms': _num(_g(20)),
                    'fornecedor': participantes.get(_g(4), {}).get('nome', _g(4)),
                })
            else:
                saidas_total += _num(_g(15))
        elif reg in ('C320', 'C490', 'C690', 'C850', 'C890', 'D590', 'D690', 'D696'):
            # resumos por CST/CFOP de documentos consolidados (NF mod. 02, ECF, NF mod. 06/29, CF-e SAT, NFC-e
            # consolidada, comunicação, transporte): mesmo leiaute CST|CFOP|ALIQ|VL_OPR
            c = _g(3).strip(); vlop = _num(_g(5))
            if c:
                d = cfop.setdefault(c, {'valor': 0.0, 'docs': set(), 'tipo': None})
                d['valor'] += vlop
                d['tipo'] = 'entrada' if c[0] in _ENTRADA_CFOP else ('saida' if c[0] in _SAIDA_CFOP else 'outro')
        elif reg == 'D190':
            c = _g(3).strip(); vlop = _num(_g(5))
            if c:
                d = cfop.setdefault(c, {'valor': 0.0, 'docs': set(), 'tipo': None})
                d['valor'] += vlop
                if cur:
                    d['docs'].add(cur[3])
                first = c[0] if c else ''
                d['tipo'] = 'entrada' if first in _ENTRADA_CFOP else ('saida' if first in _SAIDA_CFOP else 'outro')
        elif reg == 'C500':
            ind_oper = _g(2); cod_mod = _g(5)
            chv = _g(29).strip()
            cur = ('entrada' if ind_oper == '0' else 'saida', chv, _g(4),
                   chv or f'{cod_mod}-{_g(7)}-{_g(10)}-{_g(4)}')
            if ind_oper == '0':
                entradas_total += _num(_g(13))
                if cod_mod == '66':
                    tipo_doc = 'NF3-e'
                elif cod_mod == '62':
                    tipo_doc = 'NFCom'
                else:
                    tipo_doc = 'Energia/Com.'  # modelos antigos em papel (03/06/21/22/28)
                documentos.append({
                    'tipo': tipo_doc,
                    'ordem': 3, 'data': _dt(_g(11)), 'chave': chv,
                    'num': _g(10), 'valor': _num(_g(13)), 'icms': _num(_g(20)),
                    'fornecedor': participantes.get(_g(4), {}).get('nome', _g(4)),
                })
            else:
                saidas_total += _num(_g(13))
        elif reg == 'C590':
            c = _g(3).strip(); vlop = _num(_g(5))
            if c:
                d = cfop.setdefault(c, {'valor': 0.0, 'docs': set(), 'tipo': None})
                d['valor'] += vlop
                if cur:
                    d['docs'].add(cur[3])
                first = c[0] if c else ''
                d['tipo'] = 'entrada' if first in _ENTRADA_CFOP else ('saida' if first in _SAIDA_CFOP else 'outro')
        elif reg == 'E110':
            apur = {
                'debitos': _num(f[2]),
                'aj_debitos_doc': _num(f[3]),
                'aj_debitos': _num(f[4]),
                'creditos': _num(f[6]),
                'aj_creditos_doc': _num(f[7]),
                'aj_creditos': _num(f[8]),
                'deb_esp': _num(_g(15)),
                'estornos_cred': _num(f[5]), 'estornos_deb': _num(f[9]),
                'saldo_credor_ant': _num(f[10]),
                'saldo_apurado': _num(f[11]),
                'deducoes': _num(f[12]),
                'icms_recolher': _num(f[13]),
                'saldo_credor_transp': _num(f[14]),
            }
        elif reg == 'E111':
            v = _num(f[4])
            if v:
                cod = f[2].strip()
                t = cod[3] if len(cod) >= 4 else ''
                # Tabela 5.1.1, 4º caractere: 0 outros débitos, 1 estorno de créditos, 5 débito especial (somam ao imposto);
                # 2 outros créditos, 3 estorno de débitos, 4 dedução (abatem o imposto)
                ajustes.append({'codigo': cod, 'descricao': f[3].strip(), 'valor': v, 'origem': 'E111',
                                'natureza': 'debito' if t in '015' and t else 'credito',
                                'tipo': _TIPO_E111.get(t, 'Ajuste')})

    # ---- CFOP agregado (compras/vendas) ----
    compras = []
    vendas = []
    for c, d in cfop.items():
        row = {'cfop': c, 'desc': _cfop_desc(c), 'valor': round(d['valor'], 2), 'nfs': len(d['docs']),
               'venda': c in _CFOP_VENDA}
        if d['tipo'] == 'entrada':
            compras.append(row)
        elif d['tipo'] == 'saida':
            vendas.append(row)
    compras.sort(key=lambda r: -r['valor'])
    vendas.sort(key=lambda r: -r['valor'])

    # ---- rankings ----
    forn = sorted(
        ({'nome': participantes.get(cp, {}).get('nome', cp), 'cnpj': participantes.get(cp, {}).get('cnpj', ''), 'valor': round(v, 2)}
         for cp, v in forn_val.items()), key=lambda r: -r['valor'])[:8]
    prod = sorted(
        ({'nome': produtos.get(ci, ci), 'valor': round(v, 2)}
         for ci, v in prod_val.items()), key=lambda r: -r['valor'])[:10]

    # ---- Faturamento e VAF por CLASSIFICAÇÃO de CFOP ----
    vl_venda = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_VENDA)
    vl_dev_venda = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_DEV_VENDA)
    vl_compra_vaf = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_COMPRA_VAF)
    vl_dev_compra = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_DEV_COMPRA)
    vl_uso_consumo = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_USO_CONSUMO)
    vl_imobilizado = sum(d['valor'] for c, d in cfop.items() if c in _CFOP_IMOBILIZADO)

    faturamento = round(vl_venda, 2)                         # só CFOPs de venda
    vendas_liquidas = round(vl_venda - vl_dev_venda, 2)
    compras_liquidas = round(vl_compra_vaf - vl_dev_compra, 2)
    vaf = round(vendas_liquidas - compras_liquidas, 2)       # VAF = vendas líq. − compras líq.
    vaf_ro = None
    if (empresa.get('uf') or '').upper() == 'RO':
        def _sm(f):
            return round(sum(d['valor'] for c, d in cfop.items() if f(c)), 2)
        vs = _sm(lambda c: c[:1] in '567' and c not in _VAF_RO_EXCL_SAIDA)
        ve = _sm(lambda c: c[:1] in '123' and c not in _VAF_RO_EXCL_ENTRADA)
        vaf_ro = {
            'saidas': vs, 'entradas': ve, 'vaf': round(vs - ve, 2),
            'vendas': faturamento,
            'transf_saidas': _sm(lambda c: c[:1] in '567' and c[1:] in _CFOP_TRANSF and c not in _VAF_RO_EXCL_SAIDA),
            'transf_entradas': _sm(lambda c: c[:1] in '123' and c[1:] in _CFOP_TRANSF and c not in _VAF_RO_EXCL_ENTRADA),
            'excl_saidas': _sm(lambda c: c in _VAF_RO_EXCL_SAIDA),
            'excl_entradas': _sm(lambda c: c in _VAF_RO_EXCL_ENTRADA),
        }
        vaf = vaf_ro['vaf']
    icms_rec = apur.get('icms_recolher', 0.0)
    aliq_efetiva = round((icms_rec / faturamento * 100) if faturamento else 0.0, 4)

    # ---- Lista de documentos de entrada (NF-e / CT-e / NF3-e) ----
    documentos.sort(key=lambda r: (r['ordem'], r['data'] or '', r['num'] or ''))
    resumo_tipo = {}
    for dcto in documentos:
        t = resumo_tipo.setdefault(dcto['tipo'], {'tipo': dcto['tipo'], 'ordem': dcto['ordem'],
                                                  'qtd': 0, 'valor': 0.0, 'icms': 0.0})
        t['qtd'] += 1
        t['valor'] += dcto['valor']
        t['icms'] += dcto['icms']
    resumo_tipo = sorted(resumo_tipo.values(), key=lambda r: r['ordem'])
    for t in resumo_tipo:
        t['valor'] = round(t['valor'], 2); t['icms'] = round(t['icms'], 2)
    tot_doc_valor = round(sum(d['valor'] for d in documentos), 2)
    tot_doc_icms = round(sum(d['icms'] for d in documentos), 2)

    return {
        'empresa': empresa,
        'faturamento_bruto': faturamento,
        'saidas_totais': round(saidas_total, 2),             # todas as saídas (referência)
        'entradas_brutas': round(vl_compra_vaf, 2),          # compras p/ VAF (sem uso/consumo/imob.)
        'entradas_totais': round(entradas_total, 2),         # todas as entradas (referência)
        'uso_consumo': round(vl_uso_consumo, 2),
        'imobilizado': round(vl_imobilizado, 2),
        'dev_vendas': round(vl_dev_venda, 2),
        'dev_compras': round(vl_dev_compra, 2),
        'valor_adicionado': vaf,
        'vaf_ro': vaf_ro,                                    # regra do Decreto 11.908/2005 (RO), quando a UF é RO
        'apuracao': {
            'debitos': apur.get('debitos', 0.0),
            'creditos': apur.get('creditos', 0.0),
            'ajuste_creditos': apur.get('aj_creditos', 0.0),
            'ajuste_debitos': apur.get('aj_debitos', 0.0),
            'ajuste_creditos_doc': apur.get('aj_creditos_doc', 0.0),
            'ajuste_debitos_doc': apur.get('aj_debitos_doc', 0.0),
            'deducoes': apur.get('deducoes', 0.0), 'deb_esp': apur.get('deb_esp', 0.0),
            'icms_recolher': icms_rec,
            'saldo_credor_transp': apur.get('saldo_credor_transp', 0.0),
            'saldo_credor_ant': apur.get('saldo_credor_ant', 0.0),
            'estornos_cred': apur.get('estornos_cred', 0.0), 'estornos_deb': apur.get('estornos_deb', 0.0),
        },
        'aliquota_efetiva': aliq_efetiva,
        'ajustes_e111': ajustes,
        'ajustes_doc': [{'codigo': c, 'descricao': x['desc'], 'valor': round(x['valor'], 2), 'qtd': x['n'], 'origem': 'documento',
                         'natureza': 'debito' if c[2] in '345' else 'credito',
                         'tipo': 'Ajuste a débito nas notas' if c[2] in '345' else 'Ajuste a crédito nas notas'}
                        for c, x in sorted(aj_doc.items())],
        'compras_cfop': compras,
        'vendas_cfop': vendas,
        'saidas_cfop': vendas,
        'documentos_entrada': documentos,
        'resumo_tipo_doc': resumo_tipo,
        'total_doc_valor': tot_doc_valor,
        'total_doc_icms': tot_doc_icms,
        'top_fornecedores': forn,
        # todos os fornecedores do mês (o Dashboard em lote soma vários meses: só o top 8 de cada um daria um ranking errado)
        'fornecedores_todos': [{'nome': participantes.get(cp, {}).get('nome', cp), 'cnpj': participantes.get(cp, {}).get('cnpj', ''), 'valor': round(v, 2)}
                               for cp, v in forn_val.items() if v],
        'top_produtos': prod,
        'entradas_index': entradas,      # p/ conferência (chave -> dados)
        'cfop_por_chave': cfop_por_chave,  # p/ Classificação de Frete (chave -> {cfop: valor})
        'cst_por_chave': cst_por_chave,    # p/ Classificação de Frete (chave -> {cst: valor})
        'itens_c170': itens_c170,          # p/ Auditor de Classificação Fiscal (lista bruta)
        'ncm_por_item': ncm_por_item,       # p/ Auditor de Classificação Fiscal (cod_item -> NCM)
        'produtos': produtos,                # cod_item -> descrição (p/ Auditor de Classificação Fiscal)
        'saidas_index': saidas_idx,      # p/ conferência de saídas (chave -> dados)
        'cfop_c190_por_chave': cfop_c190_por_chave,  # p/ Auditor — Remessa×Retorno (chave -> [(cfop, valor)])
        'qtd_entradas': len(entradas),
        'qtd_c100': None,
    }

# --------------------------------------------------------------------------- #
# Leitura de XMLs de NF-e
# --------------------------------------------------------------------------- #
def parse_xml(path):
    t = _read_text(path)
    chave = re.search(r'Id="NFe(\d{44})"', t)
    if not chave:
        chave = re.search(r'<chNFe>(\d{44})</chNFe>', t)
    ch = chave.group(1) if chave else ''
    vnf = re.search(r'<vNF>([\d.]+)</vNF>', t)
    nnf = re.search(r'<nNF>(\d+)</nNF>', t)
    ser = re.search(r'<serie>(\d+)</serie>', t)
    emit = re.search(r'<emit>.*?<xNome>(.*?)</xNome>', t, re.S)
    cnpj = re.search(r'<emit>.*?<CNPJ>(\d+)</CNPJ>', t, re.S)
    dest_nome = re.search(r'<dest>.*?<xNome>(.*?)</xNome>', t, re.S)
    dest_cnpj = re.search(r'<dest>.*?<CNPJ>(\d+)</CNPJ>', t, re.S)
    tp = re.search(r'<tpNF>(\d)</tpNF>', t)
    dh_emi = re.search(r'<dhEmi>(\d{4}-\d{2}-\d{2})T', t) or re.search(r'<dEmi>(\d{4}-\d{2}-\d{2})</dEmi>', t)
    data_doc = ''
    if dh_emi:
        y, m, d = dh_emi.group(1).split('-')
        data_doc = f'{d}/{m}/{y}'
    # É uma NF-e/NFC-e de verdade? (tem infNFe + emitente). Eventos/cancelamentos/
    # inutilizações apontam a chave mas não têm infNFe/emit -> não são nota.
    is_nota = bool(re.search(r'<infNFe\b', t) and emit and ch)
    # XML que não é nota mas diz que a nota foi cancelada: evento de cancelamento (110111/110112) registrado
    # (cStat 135/136/155) ou resumo da NF-e (resNFe) com cSitNFe 3 = cancelada
    canc = bool(not is_nota and ch and (
        (re.search(r'<tpEvento>11011[12]</tpEvento>', t) and re.search(r'<cStat>(135|136|155)</cStat>', t))
        or (re.search(r'<resNFe\b', t) and re.search(r'<cSitNFe>3</cSitNFe>', t))))
    modelo = ch[20:22] if len(ch) == 44 else ''
    # ICMS desonerado: pares (valor, motivo) por item — vICMSDeson sempre vem
    # seguido de motDesICMS dentro do mesmo grupo <ICMSxx>, então casar nessa
    # ordem dá o valor exato de cada motivo (sem aproximação/rateio).
    pares_deson = re.findall(r'<vICMSDeson>([\d.]+)</vICMSDeson>\s*<motDesICMS>(\d+)</motDesICMS>', t)
    vdeson_total = sum(float(v) for v, _ in pares_deson)
    motivos = sorted(set(m for _, m in pares_deson))
    return {
        'arquivo': _nome_exibicao(path),
        'chave': ch,
        'data': data_doc,
        'vnf': float(vnf.group(1)) if vnf else 0.0,
        'vdeson': round(vdeson_total, 2),
        'motivos_deson': motivos,
        'deson_pares': [(round(float(v), 2), m) for v, m in pares_deson],
        'nnf': nnf.group(1) if nnf else '',
        'serie': ser.group(1) if ser else '',
        'fornecedor': (emit.group(1).strip() if emit else ''),
        'cnpj': re.sub(r'\D', '', cnpj.group(1)) if cnpj else '',
        'destinatario': (dest_nome.group(1).strip() if dest_nome else ''),
        'dest_cnpj': re.sub(r'\D', '', dest_cnpj.group(1)) if dest_cnpj else '',
        'tp': tp.group(1) if tp else '',
        'modelo': modelo,
        'is_nota': is_nota,
        'canc_evento': canc,
    }

def parse_cte(path):
    """Lê um XML de CT-e (Conhecimento de Transporte Eletrônico): dados da
    transportadora, valor do frete, CST/ICMS do próprio CT-e, e a(s) chave(s)
    de NF-e referenciada(s) no rodapé (infNFe/chave)."""
    t = _read_text(path)
    chave = re.search(r'Id="CTe(\d{44})"', t)
    ch = chave.group(1) if chave else ''
    is_cte = bool(re.search(r'<infCte\b', t) and ch)
    nct = re.search(r'<nCT>(\d+)</nCT>', t)
    ser = re.search(r'<serie>(\d+)</serie>', t)
    dh_emi = re.search(r'<dhEmi>(\d{4}-\d{2}-\d{2})T', t)
    data_doc = ''
    if dh_emi:
        y, m, d = dh_emi.group(1).split('-')
        data_doc = f'{d}/{m}/{y}'
    emit = re.search(r'<emit>.*?<xNome>(.*?)</xNome>', t, re.S)
    cnpj = re.search(r'<emit>.*?<CNPJ>(\d+)</CNPJ>', t, re.S)
    vprest = re.search(r'<vTPrest>([\d.]+)</vTPrest>', t)
    cst = re.search(r'<CST>(\d+)</CST>', t)
    vicms = re.search(r'<vICMS>([\d.]+)</vICMS>', t)
    # chaves de NF-e referenciadas (pode ter mais de uma no mesmo CT-e)
    nfes_ref = re.findall(r'<infNFe>\s*<chave>(\d{44})</chave>', t)
    return {
        'arquivo': _nome_exibicao(path),
        'chave': ch,
        'is_cte': is_cte,
        'data': data_doc,
        'nct': nct.group(1) if nct else '',
        'serie': ser.group(1) if ser else '',
        'transportadora': (emit.group(1).strip() if emit else ''),
        'cnpj': re.sub(r'\D', '', cnpj.group(1)) if cnpj else '',
        'vprest': float(vprest.group(1)) if vprest else 0.0,
        'cst': cst.group(1) if cst else '',
        'vicms': float(vicms.group(1)) if vicms else 0.0,
        'nfes_ref': nfes_ref,
    }

def _traduz_cfop_saida_para_entrada(cfop_saida):
    """O CFOP do XML vem do lado do EMITENTE (saída dele) — pra registrar
    como ENTRADA no seu SPED, troca só o 1º dígito, mantendo os últimos 3
    (é a convenção oficial: 5.102 venda dentro do estado <-> 1.102 compra
    dentro do estado; 6xxx<->2xxx outro estado; 7xxx<->3xxx exterior).
    Confirmado nos 3 XMLs reais analisados (todos CFOP 5xxx, dentro do
    estado)."""
    if not cfop_saida or len(cfop_saida) != 4:
        return None
    mapa_primeiro_digito = {'5': '1', '6': '2', '7': '3'}
    if cfop_saida[0] in '123':        # nota de entrada própria (tpNF 0): o CFOP do XML já é o de entrada
        return cfop_saida
    novo_primeiro = mapa_primeiro_digito.get(cfop_saida[0])
    return (novo_primeiro + cfop_saida[1:]) if novo_primeiro else None


def parse_xml_itens(path):
    """Extrai os dados DE CADA ITEM da NF-e — usado pra gerar as linhas C170
    quando uma nota está faltando no SPED (o `parse_xml()` de cima só lê o
    total da nota, suficiente pra comparação simples, mas não pra montar o
    C170). CFOP já vem TRADUZIDO de saída (do emitente) pra entrada (seu
    lado) — ver `_traduz_cfop_saida_para_entrada`. CST do ICMS vem do nome
    do grupo (ex.: <ICMS60> → CST 60), não de um campo <CST> isolado, que
    também existe mas repete o mesmo valor com padding diferente conforme
    o grupo (origem+CST juntos em alguns casos) — usar o grupo é mais
    confiável, confirmado nos 3 XMLs reais."""
    t = _read_text(path)
    itens = []
    for bloco in re.findall(r'<det nItem="\d+">(.*?)</det>', t, re.S):
        cprod = re.search(r'<cProd>(.*?)</cProd>', bloco)
        xprod = re.search(r'<xProd>(.*?)</xProd>', bloco)
        ncm = re.search(r'<NCM>(\d+)</NCM>', bloco)
        cfop_xml = re.search(r'<CFOP>(\d+)</CFOP>', bloco)
        vprod = re.search(r'<vProd>([\d.]+)</vProd>', bloco)
        qcom = re.search(r'<qCom>([\d.]+)</qCom>', bloco)
        ucom = re.search(r'<uCom>(.*?)</uCom>', bloco)
        # CST_ICMS no SPED é ORIGEM+CST juntos (3 dígitos, ex.: "000") — achado
        # real comparando com C170 já existente num SPED seu — não é só o
        # CST sozinho.
        grupo_icms = re.search(r'<ICMS>\s*<ICMS(\d{2,3}|SN\d{3})>(.*?)</ICMS\1>', bloco, re.S)
        orig = re.search(r'<orig>(\d)</orig>', grupo_icms.group(2)) if grupo_icms else None
        cst_num = re.search(r'<CST>(\d{2,3})</CST>', grupo_icms.group(2)) if grupo_icms else None
        vbc_icms = re.search(r'<vBC>([\d.]+)</vBC>', grupo_icms.group(2)) if grupo_icms else None
        aliq_icms = re.search(r'<pICMS>([\d.]+)</pICMS>', grupo_icms.group(2)) if grupo_icms else None
        vicms = re.search(r'<vICMS>([\d.]+)</vICMS>', bloco)
        cfop_saida = cfop_xml.group(1) if cfop_xml else None
        cst_icms_completo = None
        if orig and cst_num:
            cst_icms_completo = orig.group(1) + cst_num.group(1).zfill(2)
        itens.append({
            'codigo_produto': cprod.group(1) if cprod else '',
            'descricao': xprod.group(1) if xprod else '',
            'ncm': ncm.group(1) if ncm else '',
            'unidade': ucom.group(1) if ucom else 'UN',
            'cfop_saida_xml': cfop_saida,
            'cfop_entrada': _traduz_cfop_saida_para_entrada(cfop_saida),
            'cst_icms': cst_icms_completo,
            'valor': float(vprod.group(1)) if vprod else 0.0,
            'quantidade': float(qcom.group(1)) if qcom else 0.0,
            'vl_bc_icms': float(vbc_icms.group(1)) if vbc_icms else 0.0,
            'aliq_icms': float(aliq_icms.group(1)) if aliq_icms else 0.0,
            'valor_icms': float(vicms.group(1)) if vicms else 0.0,
        })
    return itens


def _fmt_valor_sped(v, casas=2):
    """Formata número no padrão do SPED: vírgula decimal, sem separador de
    milhar (ex.: 1234.5 -> '1234,50')."""
    return f'{v:.{casas}f}'.replace('.', ',')


def gerar_linha_c170(num_item, item, cod_nat):
    """Monta uma linha C170 completa (38 campos) a partir de um item já
    extraído do XML (`parse_xml_itens`) + a Natureza já resolvida (CFOP
    conhecido ou confirmado manualmente). Layout confirmado campo a campo
    contra um C170 real de um SPED do Rafael — os campos de PIS/COFINS/IPI
    que o XML não define claramente ficam zerados (igual o padrão visto no
    exemplo real pra item sem incidência).
    Achado real comparando com o SPED de agosto exportado do Domínio: essa
    empresa (Simples Nacional) NUNCA preenche VL_BC_ICMS/ALIQ_ICMS/VL_ICMS
    no C170 — os 1.093 C170 reais do mês vieram todos com esses 3 campos
    zerados, mesmo em itens com CST_ICMS "tributado" — o ICMS não é
    destacado item a item nesse regime. Segue a MESMA convenção aqui (fica
    zerado), em vez de usar o valor calculado a partir do XML."""
    z = '0,00'
    campos = [
        'C170', str(num_item), item['codigo_produto'], '',
        _fmt_valor_sped(item['quantidade'], 4), item['unidade'],
        _fmt_valor_sped(item['valor']), z, '0',
        item['cst_icms'] or '', item['cfop_entrada'] or '', cod_nat or '',
        z, z, z, z, z, z, '0',
        '', '', z, z, z,
        '', z, '0,0000', '0,000', '0,0000', z,
        '', z, '0,0000', '0,000', '0,0000', z,
        '', z,
    ]
    return '|' + '|'.join(campos) + '|'


def gerar_linhas_c190(itens):
    """Monta as linhas C190 (Registro Analítico do Documento) — OBRIGATÓRIAS
    logo depois dos C170 de cada nota, uma por combinação (CST_ICMS, CFOP)
    presente nos itens. Achado real (comparando contagem de C190 antes/depois
    da inserção num SPED real): faltava gerar isso — o validador (PVA) acusa
    erro estrutural sem detalhar quando falta, porque o C190 é quem fecha a
    consistência entre os itens do C170 e o total do documento.
    VL_OPR = soma de VL_ITEM dos itens do grupo; os campos de ICMS ficam
    zerados, seguindo a mesma convenção confirmada no C170 (ver
    `gerar_linha_c170`)."""
    grupos = {}
    for it in itens:
        chave = (it['cst_icms'] or '', it['cfop_entrada'] or '')
        grupos.setdefault(chave, 0.0)
        grupos[chave] += it['valor']
    linhas = []
    for (cst, cfop), vl_opr in grupos.items():
        campos = ['C190', cst, cfop, '0,00', _fmt_valor_sped(vl_opr), '0,00', '0,00', '0,00', '0,00', '0,00', '0,00', '']
        linhas.append('|' + '|'.join(campos) + '|')
    return linhas


def gerar_linha_c100(nota, cod_part, ind_emit='1'):
    """Monta a linha C100 (cabeçalho da nota) a partir dos dados já lidos
    por `parse_xml()` (nota) + o código do participante (achado no cadastro
    0150 pelo CNPJ, ou None se o fornecedor ainda não está cadastrado —
    nesse caso a nota fica pendente, não dá pra gerar C100 sem COD_PART).
    Layout confirmado contra um C100 real de SPED do Rafael."""
    if not cod_part:
        return None
    z = '0,00'
    data_sped = (nota.get('data') or '').replace('/', '')
    campos = [
        # IND_OPER 0 (entrada) · IND_EMIT: 0 = emissão própria (nota de entrada emitida pela própria empresa),
        # 1 = terceiros (Guia Prático da EFD ICMS/IPI, registro C100)
        'C100', '0', ind_emit, cod_part, '55', '00', nota.get('serie') or '1',
        nota.get('nnf') or '', nota.get('chave') or '',
        data_sped, data_sped,
        _fmt_valor_sped(nota.get('vnf') or 0), '0', z, z,
        _fmt_valor_sped(nota.get('vnf') or 0), '0', z, z, z,
        z, z, z, z, z, z, z, z, z,
    ]
    return '|' + '|'.join(campos) + '|'


def busca_cod_part_por_cnpj(texto_sped, cnpj):
    """Procura o código do participante (COD_PART) no cadastro 0150 do SPED
    pelo CNPJ do fornecedor. Devolve None se o fornecedor ainda não está
    cadastrado — nesse caso a nota fica pendente (sem COD_PART não dá pra
    montar C100 válido, precisaria criar um 0150 novo primeiro, o que fica
    de fora dessa 1ª versão)."""
    cnpj_limpo = re.sub(r'\D', '', cnpj or '')
    if not cnpj_limpo:
        return None
    for ln in texto_sped.splitlines():
        if ln.startswith('|0150|'):
            f = ln.split('|')
            if len(f) > 6:
                cnpj_linha = re.sub(r'\D', '', f[5] or f[6] or '')
                if cnpj_linha == cnpj_limpo:
                    return f[2]
    return None


def _cnpj_0000(texto_sped):
    m = re.search(r'^\|0000\|(?:[^|\n]*\|){5}(\d{14})\|', texto_sped, re.M)
    return m.group(1) if m else ''


def _entrada_propria(nota, empresa_cnpj):
    """NF-e de entrada emitida pela própria empresa (tpNF 0): estorno de NF-e não cancelada no prazo, devolução de
    venda, compra de produtor etc. No SPED vai com IND_EMIT 0 e o participante é o DESTINATÁRIO da nota."""
    return bool(empresa_cnpj and nota.get('cnpj') == empresa_cnpj and nota.get('tp') == '0')


def adicionar_notas_ao_sped(texto_sped, notas_para_incluir):
    """Insere no SPED as notas faltantes já confirmadas — recebe uma lista
    de {'nota': dict de parse_xml(), 'itens': lista de dict já com 'cod_nat'
    preenchido (confirmado, seja automático ou manual)}. Devolve
    (texto_corrigido, resumo). Reaproveita `_recalcula_bloco9_global` e
    `_recalcula_fechamentos_bloco` (mesma lógica já validada na Correção do
    SPED — qualquer inserção de linha exige recontar tudo).
    Nota SEM cod_part (fornecedor não cadastrado no 0150) é pulada e
    reportada em `resumo['puladas_sem_cadastro']` — não força um 0150 novo
    nessa 1ª versão, fica pra revisão manual."""
    linhas = texto_sped.replace('\r\n', '\n').split('\n')
    idx_c990 = next((i for i, l in enumerate(linhas) if l.startswith('|C990|')), None)
    if idx_c990 is None:
        return texto_sped, {'erro': 'Bloco C (C990) não encontrado no SPED — não deveria acontecer num SPED válido.'}

    resumo = {'notas_incluidas': 0, 'itens_incluidos': 0, 'puladas_sem_cadastro': []}
    novas_linhas = []
    emp = _cnpj_0000(texto_sped)
    for entrada in notas_para_incluir:
        nota, itens = entrada['nota'], entrada['itens']
        propria = _entrada_propria(nota, emp)
        cod_part = busca_cod_part_por_cnpj(texto_sped, nota.get('dest_cnpj', '') if propria else nota.get('cnpj', ''))
        if not cod_part:
            resumo['puladas_sem_cadastro'].append(nota.get('chave', nota.get('arquivo', '')))
            continue
        linha_c100 = gerar_linha_c100(nota, cod_part, '0' if propria else '1')
        if not linha_c100:
            resumo['puladas_sem_cadastro'].append(nota.get('chave', nota.get('arquivo', '')))
            continue
        novas_linhas.append(linha_c100)
        for i, item in enumerate(itens, start=1):
            novas_linhas.append(gerar_linha_c170(i, item, item.get('cod_nat')))
            resumo['itens_incluidos'] += 1
        novas_linhas.extend(gerar_linhas_c190(itens))
        resumo['notas_incluidas'] += 1

    if not novas_linhas:
        return texto_sped, resumo

    linhas = linhas[:idx_c990] + novas_linhas + linhas[idx_c990:]
    linhas = _recalcula_bloco9_global(linhas)
    linhas = _recalcula_fechamentos_bloco(linhas)
    return '\r\n'.join(linhas), resumo


def _expandir_zip(caminho_zip):
    """Lista os XMLs dentro de um .zip como caminhos virtuais
    "caminho_do_zip::nome_interno" — `_read_text` sabe ler isso direto da
    memória, sem nunca extrair pro disco (mais rápido: evita o antivírus do
    Windows escaneando um arquivo por vez)."""
    try:
        with zipfile.ZipFile(caminho_zip) as z:
            return [f'{caminho_zip}::{nome}' for nome in z.namelist()
                    if nome.lower().endswith('.xml') and not nome.endswith('/')]
    except zipfile.BadZipFile:
        return []


def coletar_xmls(caminhos):
    arqs = []
    for c in caminhos:
        if os.path.isdir(c):
            for ext in ('*.xml', '*.XML'):
                arqs += glob.glob(os.path.join(c, '**', ext), recursive=True)
            for ext in ('*.zip', '*.ZIP'):
                for z in glob.glob(os.path.join(c, '**', ext), recursive=True):
                    arqs += _expandir_zip(z)
        elif os.path.isfile(c):
            if c.lower().endswith('.zip'):
                arqs += _expandir_zip(c)
            else:
                arqs.append(c)
    # dedup
    vistos, out = set(), []
    for a in sorted(set(arqs)):
        out.append(a)
    return out

# --------------------------------------------------------------------------- #
# Conferência NF-e Entradas × SPED
# --------------------------------------------------------------------------- #
def _ler_situ(caminho):
    """Cache das consultas de situação na SEFAZ ({chave: {situacao, quando, ...}}) — o mesmo do Corretor."""
    if not caminho or not os.path.exists(caminho):
        return {}
    try:
        with open(caminho, encoding='utf-8') as fh:
            j = json.load(fh)
        return j.get('itens', j) if isinstance(j, dict) else {}
    except Exception:
        return {}


def aplicar_situacao_faltantes(cf, situ=None):
    """Separa, das notas faltantes no SPED, as que estão canceladas/denegadas na SEFAZ — essas não se escrituram
    (nota de terceiro cancelada não tem validade e não dá crédito). Fonte: evento de cancelamento/resumo cancelado
    que veio junto nos XMLs, ou a consulta da chave na SEFAZ autorizadora (cache). Pode rodar de novo sobre o
    resultado (ex.: depois de consultar a SEFAZ): junta tudo e separa outra vez."""
    situ = situ or {}
    evs = set(cf.get('cancel_eventos') or [])
    todas = list(cf.get('faltantes') or []) + list(cf.get('faltantes_canceladas') or [])
    ativas, canc = [], []
    n_aut = n_sem = 0
    for x in todas:
        h = situ.get(x.get('chave')) or {}
        st = h.get('situacao') or ''
        if x.get('chave') in evs and st not in ('cancelada', 'denegada'):
            x['sit'], x['sit_fonte'], x['sit_quando'] = 'cancelada', 'evento de cancelamento nos XMLs', ''
        elif st in ('cancelada', 'denegada'):
            x['sit'], x['sit_fonte'], x['sit_quando'] = st, 'consulta na SEFAZ', (h.get('quando') or '')[:10]
        elif st == 'autorizada':
            x['sit'], x['sit_fonte'], x['sit_quando'] = 'autorizada', 'consulta na SEFAZ', ''
            n_aut += 1
        else:
            x['sit'], x['sit_fonte'], x['sit_quando'] = '', '', ''
            n_sem += 1
        (canc if x['sit'] in ('cancelada', 'denegada') else ativas).append(x)
    cf['faltantes'] = ativas
    cf['faltantes_canceladas'] = canc
    cf['qtd_faltantes'] = len(ativas)
    cf['qtd_falt_canceladas'] = len(canc)
    cf['qtd_falt_autorizadas'] = n_aut
    cf['qtd_falt_sem_consulta'] = n_sem
    base = len(ativas) + int(cf.get('qtd_conciliadas') or 0) + int(cf.get('qtd_divergencias') or 0)
    cf['importadas'] = base                     # as canceladas ficam fora (contadas à parte)
    if 'total_xml_bruto' not in cf:
        cf['total_xml_bruto'] = cf.get('total_xml') or 0.0
    cf['total_xml'] = round(float(cf['total_xml_bruto']) - sum(float(x.get('vnf') or 0) for x in canc), 2)
    cf['pct_conciliado'] = round((int(cf.get('qtd_conciliadas') or 0) / base * 100) if base else 0.0, 1)
    return cf


def conferencia(sped, xml_paths, tol=0.02, situ=None):
    idx = sped.get('entradas_index', {})
    empresa_cnpj = re.sub(r'\D', '', (sped.get('empresa', {}).get('cnpj') or ''))
    faltantes, divergencias, conciliadas = [], [], []
    total_xml = 0.0
    total_sped = 0.0
    ignorados_evento = 0      # xml que não é nota (evento/cancelamento/inutilização)
    saidas = []               # notas de saída encontradas na pasta (não entram aqui)
    outra_empresa = []        # notas de entrada cujo DESTINATÁRIO não é a empresa do SPED
    chaves_com_xml = set()    # toda chave de entrada válida encontrada na pasta de XMLs
    cancel_eventos = set()    # chaves com evento de cancelamento (ou resumo cancelado) na pasta
    for p in xml_paths:
        x = parse_xml(p)
        if not x['is_nota']:
            ignorados_evento += 1
            if x.get('canc_evento'):
                cancel_eventos.add(x['chave'])
            continue
        # entrada = modelo 55 emitido por terceiro OU emitido pela própria empresa com tpNF = 0 (nota de entrada
        # própria: estorno de NF-e não cancelada no prazo, devolução de venda, compra de produtor etc. — escriturada
        # no C100 com IND_OPER 0 e IND_EMIT 0); saída = NFC-e (65) ou emitida pela própria empresa com tpNF = 1.
        propria = bool(empresa_cnpj and x['cnpj'] == empresa_cnpj)
        eh_saida = (x['modelo'] == '65') or (propria and x.get('tp') != '0')
        if eh_saida:
            saidas.append(x)
            continue
        # nota de entrada de terceiro: o destinatário TEM que ser a empresa do SPED importado.
        # se vier CNPJ de destinatário diferente, é XML de outra empresa misturado na pasta.
        # (na entrada própria o destinatário é o terceiro — o cliente da nota estornada — e isso é o normal)
        if not propria and empresa_cnpj and x['dest_cnpj'] and x['dest_cnpj'] != empresa_cnpj:
            outra_empresa.append(x)
            continue
        chaves_com_xml.add(x['chave'])
        total_xml += x['vnf']
        sp = idx.get(x['chave'])
        if not sp:
            faltantes.append({**x, 'caminho': p})
        else:
            total_sped += sp['vl']
            dif = round(x['vnf'] - sp['vl'], 2)
            if abs(dif) > tol:
                divergencias.append({**x, 'vl_sped': sp['vl'], 'dif': dif})
            else:
                conciliadas.append({**x, 'vl_sped': sp['vl']})
    importadas = len(conciliadas) + len(divergencias) + len(faltantes)
    # agrupa as notas de outra empresa por CNPJ/nome do destinatário encontrado, p/ o alerta
    outra_empresa_grp = {}
    for x in outra_empresa:
        k = x['dest_cnpj']
        g = outra_empresa_grp.setdefault(k, {'cnpj': k, 'nome': x['destinatario'], 'qtd': 0})
        g['qtd'] += 1
    # ---- direção inversa: nota ESCRITURADA no SPED sem XML correspondente na pasta ----
    sped_sem_xml = []
    for chave, dados in idx.items():
        if chave not in chaves_com_xml:
            sped_sem_xml.append({
                'chave': chave, 'nnf': dados.get('num', ''), 'fornecedor': dados.get('fornecedor', ''),
                'data': dados.get('dt', ''), 'vl': dados.get('vl', 0.0),
            })
    sped_sem_xml.sort(key=lambda r: (r['data'] or '', r['nnf'] or ''))
    cf = {
        'empresa': sped.get('empresa', {}),
        'importadas': importadas,
        'qtd_conciliadas': len(conciliadas),
        'qtd_faltantes': len(faltantes),
        'qtd_divergencias': len(divergencias),
        'encontradas': len(conciliadas) + len(divergencias),
        'total_xml': round(total_xml, 2),
        'total_sped_correspondente': round(total_sped, 2),
        'faltantes': faltantes,
        'divergencias': divergencias,
        'ignorados_evento': ignorados_evento,
        'qtd_saidas': len(saidas),
        'qtd_outra_empresa': len(outra_empresa),
        'outra_empresa_grupos': sorted(outra_empresa_grp.values(), key=lambda g: -g['qtd']),
        'sped_sem_xml': sped_sem_xml,
        'qtd_sped_sem_xml': len(sped_sem_xml),
        'total_sped_sem_xml': round(sum(r['vl'] for r in sped_sem_xml), 2),
        'pct_conciliado': round((len(conciliadas) / importadas * 100) if importadas else 0.0, 1),
        'compras_cfop': sped.get('compras_cfop', []),
    }
    cf['cancel_eventos'] = sorted(cancel_eventos)
    return aplicar_situacao_faltantes(cf, situ)

# --------------------------------------------------------------------------- #
# Logo + componentes visuais
# --------------------------------------------------------------------------- #
def _logo_uri(branca=False):
    cand = os.environ.get('FISCOCONT_LOGO') or ''
    if not cand or not os.path.exists(cand):
        here = os.path.dirname(os.path.abspath(__file__))
        cand = os.path.join(here, '..', 'assets', 'liddera-logo.png')
    if branca:                      # 2.6.12: logo sem o círculo branco, texto em branco — para cabeçalho escuro
        alt = os.path.join(os.path.dirname(cand), 'liddera-logo-branca.png')
        if os.path.exists(alt):
            cand = alt
    try:
        with open(cand, 'rb') as fh:
            return 'data:image/png;base64,' + base64.b64encode(fh.read()).decode('ascii')
    except Exception:
        return ''

def _donut(segs, cx=90, cy=90, r=66, sw=26, is_money=True):
    C = 2 * math.pi * r
    total = sum(v for _, v, _ in segs) or 1
    arcs = ''
    cum = 0.0
    for i, (label, val, color) in enumerate(segs):
        frac = (val / total) if total else 0
        seglen = max(frac * C, 0.6)
        gap = C - seglen
        rot = -90 + cum * 360
        pct = frac * 100
        val_fmt = f'R$ {_brl(val)}' if is_money else f'{int(val)}'
        arcs += (f'<circle class="donut-seg" cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-width="{sw}" '
                 f'stroke-dasharray="{seglen:.2f} {gap:.2f}" transform="rotate({rot:.2f} {cx} {cy})" '
                 f'data-label="{_esc(label)}" data-value="{_esc(val_fmt)}" data-pct="{pct:.1f}%" '
                 f'style="--sl:{seglen:.2f};stroke-dashoffset:0;animation:draw .9s {0.12*i:.2f}s ease backwards"/>')
        cum += frac
    return arcs

_CSS = """
:root{--navy:#1f2a5a;--navy2:#2b3a72;--orange:#e8632b;--ink:#243056;--ink2:#6b7392;--line:#e7ebf3;--bg:#eef1f7;--pos:#0ea472;--neg:#e23d4c;--warn:#d4711a;--card:#fff}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;background:var(--bg);color:var(--ink);padding:26px}
.wrap{max-width:1120px;margin:0 auto}
@keyframes up{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@keyframes grow{from{width:0}to{width:var(--w)}}
@keyframes draw{from{stroke-dashoffset:var(--sl)}to{stroke-dashoffset:0}}
@keyframes sweep{from{stroke-dashoffset:339}}
.sec{opacity:0;animation:up .6s ease forwards}
header{display:flex;align-items:center;gap:14px;margin-bottom:16px}
header img{width:52px;height:52px;border-radius:12px;background:#fff;padding:5px;box-shadow:0 3px 10px rgba(31,42,90,.12)}
.h-txt b{font-size:19px;color:var(--navy);font-weight:800;letter-spacing:.2px}
.h-txt div{font-size:12.5px;color:var(--ink2)}
.h-right{margin-left:auto;text-align:right;font-size:12px;color:var(--ink2)}
.h-right b{color:var(--navy)}
.tagint{margin-left:auto;background:#eef1f7;color:var(--navy);border:1px solid var(--line);border-radius:999px;padding:6px 13px;font-size:12px;font-weight:700}
.band{background:linear-gradient(120deg,var(--navy),var(--navy2));border-radius:18px;padding:20px 24px;color:#fff;box-shadow:0 10px 28px rgba(31,42,90,.28);position:relative;overflow:hidden;display:flex;align-items:center;gap:16px}
.band::after{content:"";position:absolute;right:-40px;top:-40px;width:180px;height:180px;border-radius:50%;background:rgba(232,99,43,.22)}
.band h1{font-size:20px;font-weight:800;position:relative}
.band .meta{font-size:12.5px;opacity:.86;margin-top:4px;position:relative}
.band .imp{margin-left:auto;display:flex;gap:8px;position:relative}
.ibtn{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.22);color:#fff;border-radius:10px;padding:9px 13px;font-size:12.5px;font-weight:600}
.ibtn.on{background:var(--orange);border-color:var(--orange)}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:16px 0}
.kpi{background:var(--card);border-radius:14px;padding:15px 16px;box-shadow:0 4px 14px rgba(31,42,90,.06);border:1px solid var(--line)}
.kpi .l{font-size:10.5px;letter-spacing:.5px;text-transform:uppercase;color:var(--ink2);font-weight:700}
.kpi .v{font-size:20px;font-weight:800;margin-top:6px}
.kpi.big .v{color:var(--orange)}
.cstats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:14px}
.cstat{background:var(--card);border-radius:14px;padding:16px;text-align:center;border:1px solid var(--line);box-shadow:0 4px 14px rgba(31,42,90,.05)}
.cstat .v{font-size:30px;font-weight:800}.cstat .l{font-size:11.5px;color:var(--ink2);margin-top:2px}
.cstat.ok .v{color:var(--pos)}.cstat.f .v{color:var(--neg)}.cstat.d .v{color:var(--warn)}.cstat.t .v{color:var(--navy)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px}
.card{background:var(--card);border-radius:16px;padding:18px 20px;box-shadow:0 4px 14px rgba(31,42,90,.06);border:1px solid var(--line)}
.card h3{font-size:14px;color:var(--navy);margin-bottom:14px;display:flex;align-items:center;gap:8px}
.card h3 .dot{width:8px;height:18px;border-radius:3px;background:var(--orange)}
.row{display:flex;justify-content:space-between;padding:9px 0;border-bottom:1px dashed var(--line);font-size:13.5px}
.row:last-child{border-bottom:0}.row .k{color:var(--ink2)}.row .val{font-weight:700}
.row.tot{margin-top:6px;background:var(--navy);color:#fff;border-radius:11px;padding:12px 14px;border:0}
.row.tot .k{color:#cdd6f5}.row.tot .val{color:#fff;font-size:16px}
.va{margin-top:6px;background:linear-gradient(120deg,var(--orange),#f08a3d);color:#fff;border-radius:11px;padding:12px 14px;display:flex;justify-content:space-between;font-weight:800}
.bar-item{margin-bottom:11px;opacity:0;animation:up .5s ease forwards}
.bar-head{display:flex;align-items:center;gap:8px;font-size:12px;margin-bottom:5px}
.cfop{background:var(--navy);color:#fff;border-radius:6px;padding:2px 7px;font-weight:700;font-size:11px}
.bar-desc{color:var(--ink);flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.bar-nfs{color:var(--ink2)}.bar-val{font-weight:700}
.bar{height:10px;background:#eef1f7;border-radius:6px;overflow:hidden}.bar.sm{height:8px}
.bar>span{display:block;height:100%;border-radius:6px;width:var(--w);animation:grow 1s ease forwards}
.rk{display:flex;gap:10px;align-items:center;margin-bottom:10px;opacity:0;animation:up .5s ease forwards}
.rk-n{width:22px;height:22px;border-radius:6px;background:var(--navy);color:#fff;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;flex:0 0 auto}
.rk-body{flex:1}.rk-top{display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px}
.rk-name{color:var(--ink);overflow:hidden;white-space:nowrap;text-overflow:ellipsis}.rk-val{font-weight:700}
.donut-row{display:flex;align-items:center;gap:18px}
.donut{position:relative;width:180px;height:180px;flex:0 0 auto}
.donut-seg{cursor:pointer;transition:opacity .15s}
.donut:hover .donut-seg:not(:hover){opacity:.35}
.dtip{position:fixed;pointer-events:none;z-index:9999;background:var(--navy,#1f2a5a);color:#fff;
  font-size:11.5px;font-weight:600;padding:8px 11px;border-radius:9px;box-shadow:0 8px 22px rgba(0,0,0,.28);
  white-space:nowrap;opacity:0;transform:translate(-50%,-115%);transition:opacity .1s;top:0;left:0}
.dtip b{display:block;font-size:12.5px;margin-bottom:2px;font-weight:800}
.dtip.show{opacity:1}
.donut .center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center}
.donut .center .big{font-size:24px;font-weight:800;color:var(--navy)}.donut .center .sm{font-size:11px;color:var(--ink2)}
.legend{flex:1;display:flex;flex-direction:column;gap:9px}
.lg{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--ink)}
.lg .dot{width:11px;height:11px;border-radius:3px;flex:0 0 auto}.lg b{margin-left:auto;font-weight:700}.lg .pc{color:var(--ink2);width:44px;text-align:right}
.valrec{display:flex;flex-direction:column;gap:12px}
.vr .top{display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:5px}
.vr-dif{background:rgba(212,113,26,.1);border:1px solid rgba(212,113,26,.25);border-radius:11px;padding:11px 14px;display:flex;justify-content:space-between;font-weight:700;color:var(--warn)}
.vr-ok{background:rgba(14,164,114,.1);border:1px solid rgba(14,164,114,.28);border-radius:11px;padding:11px 14px;display:flex;justify-content:space-between;font-weight:700;color:var(--pos)}
.conf{background:var(--card);border-radius:18px;padding:20px;border:1px solid var(--line);box-shadow:0 6px 18px rgba(31,42,90,.08);border-top:4px solid var(--orange)}
table.pend{width:100%;border-collapse:collapse;font-size:12.5px}
table.pend th{text-align:left;color:var(--ink2);font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:8px 10px;border-bottom:1px solid var(--line)}
table.pend td{padding:9px 10px;border-bottom:1px solid var(--line)}
table.pend td.chave{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:10px;letter-spacing:-.2px;color:#475069;word-break:break-all;max-width:200px}
.descarte{background:#f7f8fc;border:1px solid var(--line);border-radius:10px;padding:9px 14px;font-size:11.5px;color:var(--ink2);margin-bottom:14px}
.alerta-oe{background:#fff1f2;border:1.5px solid #f4a5ac;border-radius:14px;padding:16px 20px;margin-bottom:16px}
.alerta-oe-t{font-size:14px;font-weight:800;color:#c81e35;margin-bottom:6px}
.alerta-oe-s{font-size:12.5px;color:#8a3a42;line-height:1.5;margin-bottom:10px}
.alerta-oe-l{margin:0;padding-left:20px;font-size:12.5px;color:#7a2e35;line-height:1.7}
.tag{padding:3px 9px;border-radius:999px;font-size:10.5px;font-weight:700;white-space:nowrap}
.tag.f{background:rgba(226,61,76,.14);color:var(--neg)}.tag.d{background:rgba(212,113,26,.16);color:var(--warn)}.tag.c{background:#e2e8f0;color:#475569}
.tag.custo{background:rgba(14,164,114,.14);color:var(--pos)}.tag.desp{background:rgba(212,113,26,.16);color:var(--warn)}
.tag.imob{background:rgba(58,123,213,.14);color:#3a7bd5}.tag.na{background:#eef1f7;color:var(--ink2)}
.emptyok{padding:22px;text-align:center;color:var(--pos);font-weight:600}
footer{text-align:center;color:var(--ink2);font-size:11px;margin-top:18px}
.dz-grid{display:grid;grid-template-columns:1.15fr .85fr;gap:14px;margin-bottom:16px}
.dz-donut-card{padding:20px}
.dz-highlight-card{background:linear-gradient(150deg,var(--navy),#2b3a72);color:#fff;border-radius:16px;padding:22px 24px;
  box-shadow:0 12px 30px rgba(31,42,90,.22);display:flex;flex-direction:column;justify-content:center}
.dz-hl-t{font-size:12px;text-transform:uppercase;letter-spacing:.6px;color:#c7cbe8;font-weight:800;margin-bottom:14px}
.dz-hl-row{display:flex;justify-content:space-between;gap:14px;padding:10px 0;border-bottom:1px solid rgba(255,255,255,.14);font-size:13.5px}
.dz-hl-row:last-of-type{border-bottom:0}
.dz-hl-row b{font-size:15px}
.dz-hl-note{margin-top:14px;font-size:11.5px;color:#c7cbe8;line-height:1.5}
.dz-empty{text-align:center;padding:54px 24px;background:#fff;border:1px solid var(--line);border-radius:16px;box-shadow:0 4px 14px rgba(31,42,90,.05)}
.dz-empty-ic{width:56px;height:56px;margin:0 auto 16px;border-radius:50%;background:#f3f5fb;display:flex;align-items:center;justify-content:center;color:var(--ink2)}
.dz-empty-ic svg{width:28px;height:28px}
.dz-empty h3{font-size:17px;color:var(--navy);margin-bottom:8px;font-weight:800}
.dz-empty p{color:var(--ink2);font-size:13.5px;max-width:480px;margin:0 auto;line-height:1.65}
.dz-grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:16px}
@media(max-width:820px){.dz-grid,.dz-grid2{grid-template-columns:1fr}}
"""

_COUNT_JS = """
<script>
function fmtBRL(n){return 'R$ ' + n.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});}
function fmtInt(n){return Math.round(n).toLocaleString('pt-BR');}
document.querySelectorAll('.cnt').forEach(function(el){
  var t=parseFloat(el.dataset.t), isInt=el.dataset.int==='1', dur=1100, t0=performance.now();
  function step(now){var p=Math.min(1,(now-t0)/dur);p=1-Math.pow(1-p,3);var v=t*p;
    el.textContent=isInt?fmtInt(v):fmtBRL(v); if(p<1)requestAnimationFrame(step);}
  requestAnimationFrame(step);
});
(function(){
  var segs = document.querySelectorAll('.donut-seg');
  if(!segs.length) return;
  var tip=document.createElement('div'); tip.className='dtip';
  var tb=document.createElement('b'); var ts=document.createElement('span');
  tip.appendChild(tb); tip.appendChild(ts); document.body.appendChild(tip);
  segs.forEach(function(seg){
    seg.addEventListener('mousemove', function(e){
      tb.textContent = seg.dataset.label;
      ts.textContent = seg.dataset.value + ' · ' + seg.dataset.pct;
      tip.style.left = e.clientX + 'px';
      tip.style.top = (e.clientY - 10) + 'px';
      tip.classList.add('show');
    });
    seg.addEventListener('mouseleave', function(){ tip.classList.remove('show'); });
  });
})();
</script>
"""

def _bars(rows, cor, maxv):
    out = ''
    for i, r in enumerate(rows):
        w = (r['valor'] / maxv * 100) if maxv else 0
        out += (f'<div class="bar-item" style="animation-delay:{0.05*i:.2f}s">'
                f'<div class="bar-head"><span class="cfop">{_esc(r["cfop"])}</span>'
                f'<span class="bar-desc">{_esc(r["desc"])}</span>'
                f'<span class="bar-nfs">{r["nfs"]} NF</span>'
                f'<span class="bar-val">R$ {_brl(r["valor"])}</span></div>'
                f'<div class="bar"><span style="--w:{w:.1f}%;background:{cor}"></span></div></div>')
    return out or '<div style="color:var(--ink2);font-size:12.5px">Sem dados.</div>'

def _rank(rows, cor):
    if not rows:
        return '<div style="color:var(--ink2);font-size:12.5px">Sem dados.</div>'
    mx = max(r['valor'] for r in rows) or 1
    out = ''
    for i, r in enumerate(rows):
        w = r['valor'] / mx * 100
        out += (f'<div class="rk" style="animation-delay:{0.05*i:.2f}s"><div class="rk-n">{i+1}</div>'
                f'<div class="rk-body"><div class="rk-top"><span class="rk-name">{_esc(r["nome"])}</span>'
                f'<span class="rk-val">R$ {_brl(r["valor"])}</span></div>'
                f'<div class="bar sm"><span style="--w:{w:.1f}%;background:{cor}"></span></div></div></div>')
    return out

# --------------------------------------------------------------------------- #
# Dashboard do cliente (SPED)
# --------------------------------------------------------------------------- #
def _vaf_ro_html(d):
    v = d['vaf_ro']
    return (f'<div class="row"><span class="k">+ Saídas da EFD (Blocos C e D)</span><span class="val" style="color:var(--pos)">R$ {_brl(v["saidas"])}</span></div>'
            f'<div class="row"><span class="k" style="padding-left:14px">vendas R$ {_brl(v["vendas"])} · transferências R$ {_brl(v["transf_saidas"])}</span><span class="val"></span></div>'
            f'<div class="row"><span class="k">− Entradas da EFD (Blocos C e D)</span><span class="val" style="color:var(--neg)">R$ {_brl(v["entradas"])}</span></div>'
            f'<div class="row"><span class="k" style="padding-left:14px">inclui transferências recebidas R$ {_brl(v["transf_entradas"])}</span><span class="val"></span></div>'
            f'<div class="va"><span>= Valor adicionado</span><span>R$ {_brl(v["vaf"])}</span></div>'
            f'<div style="font-size:10.5px;color:var(--ink2);margin-top:8px;line-height:1.45">Regra de RO: Decreto 11.908/2005, art. 8º, § 3º '
            f'(red. Decreto 22.533/2018) — ΣVS − ΣVE da EFD. Ficam fora os CFOPs listados no decreto (ativo, uso e consumo, '
            f'bonificação, remessas, frete 1.932/2.932, 5.949...): saídas R$ {_brl(v["excl_saidas"])} e entradas R$ {_brl(v["excl_entradas"])}.</div>')


def _linhas_apuracao(ap):
    """Linhas do quadro Apuração do ICMS, na ordem do E110: o que soma ao imposto em vermelho, o que abate em verde."""
    def g(k):
        return ap.get(k, 0.0) or 0.0
    lin = []
    def row(txt, v, deb, sempre=False):
        if v or sempre:
            cor = 'var(--neg)' if deb else 'var(--pos)'
            lin.append(f'<div class="row"><span class="k">{txt}</span><span class="val" style="color:{cor}">{"+ " if deb else "− "}R$ {_brl(v)}</span></div>')
    row('Ajustes a débito nas notas (C197/D197)', g('ajuste_debitos_doc'), True)
    row('Ajustes a débito (E111)', g('ajuste_debitos'), True)
    row('Estornos de créditos', g('estornos_cred'), True)
    lin.append(f'<div class="row"><span class="k">Créditos (ICMS s/ compras)</span><span class="val">− R$ {_brl(g("creditos"))}</span></div>')
    row('Ajustes a crédito nas notas (C197/D197)', g('ajuste_creditos_doc'), False)
    row('Ajustes de créditos (E111)', g('ajuste_creditos'), False, sempre=not (g('ajuste_creditos_doc') or g('estornos_deb')))
    row('Estornos de débitos', g('estornos_deb'), False)
    row('Deduções', g('deducoes'), False)
    return ''.join(lin)


def gerar_dashboard_sped_html(d):
    emp = d['empresa']
    ap = d['apuracao']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    cmax = max((r['valor'] for r in d['compras_cfop']), default=1)
    vmax = max((r['valor'] for r in d['vendas_cfop']), default=1)
    ajustes_html = ''
    _aj = list(d.get('ajustes_e111') or []) + list(d.get('ajustes_doc') or [])
    for a in sorted(_aj, key=lambda x: x.get('natureza') != 'debito'):
        deb = a.get('natureza') == 'debito'
        desc = a.get('descricao') or a.get('tipo') or ''
        if a.get('origem') == 'documento':
            desc = f'{desc} · {a.get("qtd", 0)} nota(s)' if a.get('descricao') else f'{a.get("tipo")} ({a.get("qtd", 0)} nota(s))'
        tag = (f'<span class="ajt {"d" if deb else "c"}">{"Débito" if deb else "Crédito"}</span>')
        ajustes_html += (f'<div class="row"><span class="k">{tag}{_esc(a["codigo"])} · {_esc(desc)[:80]}</span>'
                         f'<span class="val" style="color:var({"--neg" if deb else "--pos"})">{"+ " if deb else "− "}R$ {_brl(a["valor"])}</span></div>')
    if not ajustes_html:
        ajustes_html = '<div style="color:var(--ink2);font-size:12.5px">Sem ajustes na apuração.</div>'

    # Saldo credor (E110, numeração do Guia Prático da EFD ICMS/IPI, REG = campo 01): campo 10 VL_SLD_CREDOR_ANT =
    # saldo credor do período anterior; campo 14 VL_SLD_CREDOR_TRANSPORTAR = saldo credor a transportar para o seguinte. Quando o período fecha credor, a barra mostra
    # quanto dos créditos foi usado para abater os débitos e quanto sobra para o próximo mês.
    sc_ant = ap.get('saldo_credor_ant', 0.0) or 0.0
    sc_transp = ap.get('saldo_credor_transp', 0.0) or 0.0
    sc_ant_row = (f'<div class="row"><span class="k">Saldo credor do período anterior</span>'
                  f'<span class="val" style="color:var(--pos)">R$ {_brl(sc_ant)}</span></div>') if sc_ant > 0 else ''
    sc_box = ''
    if sc_transp > 0:
        deb_tot = (ap.get('debitos', 0.0) or 0.0) + (ap.get('ajuste_debitos', 0.0) or 0.0) + (ap.get('ajuste_debitos_doc', 0.0) or 0.0) + (ap.get('estornos_cred', 0.0) or 0.0)
        disp = deb_tot + sc_transp
        p_deb = max(0.0, min(100.0, deb_tot / disp * 100)) if disp else 0.0
        p_sobra = 100.0 - p_deb
        sc_box = f"""<div class="scbox">
        <div class="sc-top"><span><b>Saldo credor a transportar</b><small>vai para o próximo período</small></span><span class="sc-v cnt" data-t="{sc_transp}">R$ {_brl(sc_transp)}</span></div>
        <div class="sc-bar"><i class="u" style="--w:{p_deb:.1f}%"></i><i class="s" style="--w:{p_sobra:.1f}%"></i></div>
        <div class="sc-leg"><span><i class="u"></i>Usado para abater os débitos · R$ {_brl(deb_tot)}</span><span><i class="s"></i>Sobra para o próximo mês · R$ {_brl(sc_transp)}</span></div>
        <div class="sc-nota">Os créditos do mês{', os ajustes' if (ap.get('ajuste_creditos') or 0) > 0 else ''}{' e o saldo credor anterior' if sc_ant > 0 else ''} superaram os débitos: não há ICMS a recolher neste mês. A sobra é aproveitada na apuração do próximo mês.</div>
      </div>"""

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Apuração ICMS · {_esc(emp.get('empresa',''))}</title>
<style>{_CSS}
.ajt{{display:inline-block;font-size:10px;font-weight:700;border-radius:5px;padding:1px 6px;margin-right:8px;vertical-align:1px}}.ajt.d{{background:rgba(226,61,76,.12);color:var(--neg)}}.ajt.c{{background:rgba(14,164,114,.12);color:var(--pos)}}
.scbox{{margin-top:12px;border-radius:14px;padding:14px 16px;background:linear-gradient(135deg,#e9f8f1,#f3fbf7);border:1px solid #b7e6cf;animation:fadeUp .6s .3s both}}
.sc-top{{display:flex;justify-content:space-between;align-items:center;gap:10px}}.sc-top b{{display:block;color:#0a6b47;font-size:13.5px}}.sc-top small{{color:#3f8f6c;font-size:11.5px}}
.sc-v{{font-size:20px;font-weight:800;color:#0a7a52}}
.sc-bar{{display:flex;height:12px;border-radius:8px;background:#d7efe3;overflow:hidden;margin:12px 0 8px}}
.sc-bar i{{display:block;height:100%;width:0;animation:scW 1.3s cubic-bezier(.2,.8,.2,1) .5s forwards}}.sc-bar i.u{{background:#9fb3d9}}.sc-bar i.s{{background:linear-gradient(90deg,#10b981,#0ea472)}}
@keyframes scW{{to{{width:var(--w)}}}}
.sc-leg{{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:11.5px;color:#4a5a73}}.sc-leg i{{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px;vertical-align:-1px}}.sc-leg i.u{{background:#9fb3d9}}.sc-leg i.s{{background:#10b981}}
.sc-nota{{font-size:11px;color:#5a6b80;margin-top:8px;line-height:1.45}}
@keyframes fadeUp{{from{{opacity:0;transform:translateY(6px)}}to{{opacity:1;transform:none}}}}
</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>Liddera | Inteligência em Negócios</b><div>Apuração ICMS · EFD-ICMS/IPI</div></div>
    <div class="h-right"><div>Período: <b>{_esc(emp.get('periodo',''))}</b></div><div>{_esc(emp.get('uf',''))}</div></div>
  </header>
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(emp.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(emp.get('cnpj',''))} · IE {_esc(emp.get('ie',''))} · {_esc(emp.get('uf',''))} · Contribuinte do ICMS</div>
  </div></div>
  <div class="kpis sec" style="animation-delay:.1s">
    <div class="kpi"><div class="l">Faturamento bruto</div><div class="v cnt" data-t="{d['faturamento_bruto']}">R$ {_brl(d['faturamento_bruto'])}</div></div>
    <div class="kpi"><div class="l">ICMS débitos</div><div class="v cnt" data-t="{ap['debitos']}">R$ {_brl(ap['debitos'])}</div></div>
    <div class="kpi"><div class="l">ICMS créditos</div><div class="v" style="color:var(--ink2)">R$ {_brl(ap['creditos'])}</div></div>
    <div class="kpi big"><div class="l">ICMS a recolher</div><div class="v cnt" data-t="{ap['icms_recolher']}">R$ {_brl(ap['icms_recolher'])}</div></div>
    <div class="kpi"><div class="l">Alíquota efetiva</div><div class="v" style="color:var(--navy)">{_brl(d['aliquota_efetiva'])}%</div></div>
  </div>
  <div class="grid2">
    <div class="card sec" style="animation-delay:.15s"><h3><span class="dot"></span>Apuração do ICMS</h3>
      <div class="row"><span class="k">Débitos (ICMS s/ saídas)</span><span class="val">R$ {_brl(ap['debitos'])}</span></div>
      {_linhas_apuracao(ap)}
      {sc_ant_row}<div class="row tot"><span class="k">ICMS a recolher</span><span class="val">R$ {_brl(ap['icms_recolher'])}</span></div>
      {sc_box}
    </div>
    <div class="card sec" style="animation-delay:.2s"><h3><span class="dot"></span>VAF Fiscal</h3>
      {_vaf_ro_html(d) if d.get('vaf_ro') else f'''<div class="row"><span class="k">+ Vendas (CFOP de venda)</span><span class="val" style="color:var(--pos)">R$ {_brl(d['faturamento_bruto'])}</span></div>
      <div class="row"><span class="k">− Devolução de vendas</span><span class="val">R$ {_brl(d['dev_vendas'])}</span></div>
      <div class="row"><span class="k">− Compras p/ comercialização/industrialização</span><span class="val" style="color:var(--neg)">R$ {_brl(d['entradas_brutas'])}</span></div>
      <div class="row"><span class="k">+ Devolução de compras</span><span class="val">R$ {_brl(d['dev_compras'])}</span></div>
      <div class="va"><span>= Valor adicionado</span><span>R$ {_brl(d['valor_adicionado'])}</span></div>
      <div style="font-size:10.5px;color:var(--ink2);margin-top:8px;line-height:1.45">Não entram no VAF: uso e consumo (R$ {_brl(d.get('uso_consumo',0))}) e imobilizado (R$ {_brl(d.get('imobilizado',0))}).</div>'''}
    </div>
  </div>
  <div class="grid2">
    <div class="card sec" style="animation-delay:.25s"><h3><span class="dot"></span>Entradas por CFOP</h3>{_bars(d['compras_cfop'][:8],'var(--navy)',cmax)}</div>
    <div class="card sec" style="animation-delay:.3s"><h3><span class="dot"></span>Saídas por CFOP</h3>{_bars(d['vendas_cfop'][:8],'var(--orange)',vmax)}</div>
  </div>
  <div class="grid2">
    <div class="card sec" style="animation-delay:.35s"><h3><span class="dot"></span>Top fornecedores</h3>{_rank(d['top_fornecedores'],'var(--navy)')}</div>
    <div class="card sec" style="animation-delay:.4s"><h3><span class="dot"></span>Top produtos em compras</h3>{_rank(d['top_produtos'],'var(--orange)')}</div>
  </div>
  <div class="card sec" style="animation-delay:.45s"><h3><span class="dot"></span>Ajustes da apuração</h3>{ajustes_html}</div>
  <footer>Gerado pelo FiscoCont+ · Liddera | Inteligência em Negócios Ltda · www.lidderacont.com.br</footer>
</div>{_COUNT_JS}</body></html>"""

# --------------------------------------------------------------------------- #
# Dashboard da Conferência (interno)
# --------------------------------------------------------------------------- #
def conferencia_desoneracao(xml_paths):
    """Conferência do ICMS desonerado nas notas de ENTRADA, a partir do que o
    fornecedor informou no XML (campos vICMSDeson/motDesICMS). Funciona só com
    os XMLs — não precisa de SPED. A empresa é descoberta pelo destinatário
    mais frequente entre os XMLs importados (assumindo que a pasta é de
    entradas de uma única empresa); NFC-e (modelo 65) e notas emitidas por
    essa empresa são sempre tratadas como saída, fora do escopo. Não compara
    com o SPED porque o registro C170 exportado pelo Domínio, nos arquivos
    testados, não traz esse campo — então não há com o que comparar ali."""
    notas = []
    ignorados_evento = 0
    for p in xml_paths:
        x = parse_xml(p)
        if not x['is_nota']:
            ignorados_evento += 1
            continue
        notas.append(x)

    # NFC-e (modelo 65) é sempre saída — não entra no cálculo de quem é "a empresa"
    saidas_nfce = [x for x in notas if x['modelo'] == '65']
    candidatos = [x for x in notas if x['modelo'] != '65']

    cnt_dest = {}
    for x in candidatos:
        if x['dest_cnpj']:
            cnt_dest[x['dest_cnpj']] = cnt_dest.get(x['dest_cnpj'], 0) + 1
    empresa_cnpj = max(cnt_dest, key=cnt_dest.get) if cnt_dest else ''
    empresa_nome = next((x['destinatario'] for x in candidatos if x['dest_cnpj'] == empresa_cnpj), '')

    com_deson, sem_deson = [], []
    saidas = len(saidas_nfce)
    outra_empresa = 0
    for x in candidatos:
        if empresa_cnpj and x['cnpj'] == empresa_cnpj:
            saidas += 1  # NF-e emitida pela própria empresa = saída, não entrada
            continue
        if empresa_cnpj and x['dest_cnpj'] and x['dest_cnpj'] != empresa_cnpj:
            outra_empresa += 1
            continue
        if x['vdeson'] > 0:
            com_deson.append(x)
        else:
            sem_deson.append(x)
    com_deson.sort(key=lambda r: -r['vdeson'])
    sem_deson.sort(key=lambda r: -r['vnf'])
    por_motivo = {}
    for x in com_deson:
        for valor, m in (x.get('deson_pares') or []):
            g = por_motivo.setdefault(m, {'motivo': m, 'qtd': 0, 'valor': 0.0})
            g['qtd'] += 1
            g['valor'] += valor
    for g in por_motivo.values():
        g['valor'] = round(g['valor'], 2)

    todas_datas = [x['data'] for x in (com_deson + sem_deson) if x.get('data')]
    periodo = ''
    if todas_datas:
        def _k(s):
            d, m, a = s.split('/')
            return (a, m, d)
        ds = sorted(todas_datas, key=_k)
        periodo = ds[0] if ds[0] == ds[-1] else f'{ds[0]} a {ds[-1]}'

    return {
        'empresa': {'empresa': empresa_nome, 'cnpj': empresa_cnpj, 'periodo': periodo},
        'identificado': len(com_deson) > 0,
        'qtd_com_deson': len(com_deson),
        'qtd_sem_deson': len(sem_deson),
        'qtd_total_entradas': len(com_deson) + len(sem_deson),
        'total_deson': round(sum(x['vdeson'] for x in com_deson), 2),
        'total_notas_valor': round(sum(x['vnf'] for x in com_deson), 2),
        'notas': com_deson,
        'notas_sem_deson': sem_deson,
        'por_motivo': sorted(por_motivo.values(), key=lambda g: -g['valor']),
        'ignorados_evento': ignorados_evento,
        'qtd_saidas': saidas,
        'qtd_outra_empresa': outra_empresa,
    }


def gerar_desoneracao_html(cf):
    md = cf['empresa']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''

    # ALERTA (forte, no topo): notas de SAÍDA ou de outra empresa importadas por engano.
    # Este módulo é só de ENTRADAS — se aparecer saída aqui, é erro de seleção da pasta.
    alerta_html = ''
    if cf.get('qtd_saidas') or cf.get('qtd_outra_empresa'):
        itens = []
        if cf.get('qtd_saidas'):
            itens.append(f'<li><b>{cf["qtd_saidas"]} arquivo(s) de nota de SAÍDA</b> — este módulo é só de entradas; notas de saída não pertencem aqui.</li>')
        if cf.get('qtd_outra_empresa'):
            itens.append(f'<li><b>{cf["qtd_outra_empresa"]} arquivo(s) de outra empresa</b> — destinatário diferente da empresa do SPED importado.</li>')
        alerta_html = f"""<div class="alerta-oe">
          <div class="alerta-oe-t">⚠ Erro: arquivos fora do escopo desta conferência foram importados</div>
          <div class="alerta-oe-s">A <b>Conferência ICMS Desonerado</b> é exclusiva para XMLs de <b>entrada</b>. Os itens abaixo
          foram identificados na pasta importada e ficaram <b>de fora</b> do cálculo — confira se selecionou a pasta certa:</div>
          <ul class="alerta-oe-l">{''.join(itens)}</ul>
        </div>"""

    if not cf['identificado']:
        corpo = f"""<div class="dz-empty sec" style="animation-delay:.15s">
          <div class="dz-empty-ic">
            <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.6"/>
            <path d="M9 9l6 6M15 9l-6 6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </div>
          <h3>Nenhum ICMS desonerado identificado</h3>
          <p>Não foi identificado ICMS desonerado nos documentos fiscais de entrada desta conferência
            ({cf['qtd_total_entradas']} nota(s) analisada(s)). Nenhum XML trouxe os campos
            <b>vICMSDeson</b>/<b>motDesICMS</b> preenchidos.</p>
        </div>"""
    else:
        pct_com = round((cf['qtd_com_deson'] / cf['qtd_total_entradas'] * 100) if cf['qtd_total_entradas'] else 0, 1)
        segs_cs = [('Com ICMS desonerado', cf['qtd_com_deson'], '#e8632b'),
                   ('Sem ICMS desonerado', cf['qtd_sem_deson'], '#e2e6f3')]
        arcs_cs = _donut(segs_cs, is_money=False)
        leg_cs = ''.join(
            f'<div class="lg"><span class="dot" style="background:{c}"></span>{_esc(l)}<b>{v}</b>'
            f'<span class="pc">{(v/cf["qtd_total_entradas"]*100 if cf["qtd_total_entradas"] else 0):.1f}%</span></div>'
            for l, v, c in segs_cs)
        rows = ''.join(
            f'<tr data-v="{x["vdeson"]:.2f}"><td>{_esc(x["data"])}</td><td>{_esc(x["nnf"])}</td><td>{_esc(x["fornecedor"])[:40]}</td>'
            f'<td class="chave">{_esc(x["chave"])}</td><td class="num nw">R$ {_brl(x["vnf"])}</td>'
            f'<td class="num nw" style="color:var(--pos);font-weight:700">R$ {_brl(x["vdeson"])}</td></tr>'
            for x in cf['notas'])
        rows_sem = ''.join(
            f'<tr><td>{_esc(x["data"])}</td><td>{_esc(x["nnf"])}</td><td>{_esc(x["fornecedor"])[:40]}</td>'
            f'<td class="chave">{_esc(x["chave"])}</td><td class="num nw">R$ {_brl(x["vnf"])}</td></tr>'
            for x in cf.get('notas_sem_deson', []))
        busca = lambda alvo, total: (
            f'<div class="nfbusca"><span class="nfb-ic">🔎</span><input type="search" data-alvo="{alvo}" '
            f'placeholder="Pesquisar NF-e: número, fornecedor, chave, data ou valor" autocomplete="off">'
            f'<span class="nfb-cont" id="{alvo}-cont">{total} nota(s)</span></div>')
        corpo = f"""
  <div class="cstats sec" style="animation-delay:.1s">
    <div class="cstat t"><div class="v cnt" data-t="{cf['qtd_total_entradas']}" data-int="1">0</div><div class="l">Entradas analisadas</div></div>
    <div class="cstat ok"><div class="v cnt" data-t="{cf['qtd_com_deson']}" data-int="1">0</div><div class="l">Com ICMS desonerado</div></div>
    <div class="cstat"><div class="v cnt" data-t="{cf['qtd_sem_deson']}" data-int="1">0</div><div class="l">Sem ICMS desonerado</div></div>
    <div class="cstat"><div class="v" style="font-size:20px">R$ {_brl(cf['total_deson'])}</div><div class="l">Total desonerado</div></div>
    <div class="cstat"><div class="v" style="font-size:20px">R$ {_brl(cf['total_notas_valor'])}</div><div class="l">Valor das notas c/ deson.</div></div>
  </div>
  <div class="dz-grid sec" style="animation-delay:.15s">
    <div class="card dz-donut-card"><h3><span class="dot"></span>Notas com × sem ICMS desonerado</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_cs}</svg>
        <div class="center"><div class="big">{_brl(pct_com)}%</div><div class="sm">c/ desoneração</div></div></div>
        <div class="legend">{leg_cs}</div></div></div>
    <div class="card dz-highlight-card">
      <div class="dz-hl-t">Resumo financeiro</div>
      <div class="dz-hl-row"><span>Valor total desonerado</span><b>R$ {_brl(cf['total_deson'])}</b></div>
      <div class="dz-hl-row"><span>Valor das notas com desoneração</span><b>R$ {_brl(cf['total_notas_valor'])}</b></div>
      <div class="dz-hl-row"><span>Notas analisadas nesta conferência</span><b>{cf['qtd_total_entradas']}</b></div>
      <div class="dz-hl-note">Reflete só o que os fornecedores informaram nos XMLs — sem comparação com o SPED.</div>
    </div>
  </div>
  <div class="card sec docwrap" style="animation-delay:.25s"><h3><span class="dot"></span>Notas com ICMS desonerado</h3>
    {busca('nfcom', cf['qtd_com_deson'])}
    <table><thead><tr><th>Data</th><th>NF-e</th><th>Fornecedor</th><th>Chave de acesso (44 dígitos)</th>
      <th class="num">Valor da nota</th><th class="num">ICMS desonerado</th></tr></thead>
      <tbody id="nfcom">{rows}</tbody></table><div class="nfb-vazio" id="nfcom-vazio" hidden>Nenhuma nota encontrada com essa pesquisa.</div></div>
  <div class="card sec docwrap" style="animation-delay:.3s;margin-top:14px"><h3><span class="dot"></span>Notas sem ICMS desonerado</h3>
    {busca('nfsem', cf['qtd_sem_deson'])}
    <table><thead><tr><th>Data</th><th>NF-e</th><th>Fornecedor</th><th>Chave de acesso (44 dígitos)</th>
      <th class="num">Valor da nota</th></tr></thead>
      <tbody id="nfsem">{rows_sem}</tbody></table><div class="nfb-vazio" id="nfsem-vazio" hidden>Nenhuma nota encontrada com essa pesquisa.</div></div>"""

    descarte = []
    if cf.get('ignorados_evento'):
        descarte.append(f'{cf["ignorados_evento"]} arquivo(s) de evento/cancelamento')
    descarte_html = ('<div class="descarte">Ignorados nesta conferência: ' + ' · '.join(descarte) + '.</div>') if descarte else ''

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Conferência ICMS Desonerado · {_esc(md.get('empresa',''))}</title>
<style>{_CSS}</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>FiscoCont+ · Módulo Fiscal</b><div>Conferência ICMS Desonerado · notas de entrada, a partir dos XMLs</div></div>
    <span class="tagint">uso interno do escritório</span></header>
  {alerta_html}
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(md.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(md.get('cnpj',''))} · {_esc(md.get('periodo',''))}</div>
  </div></div>
  {descarte_html}
  {corpo}
  <div class="nota" style="margin-top:16px">Esta conferência reflete o que os fornecedores informaram nos XMLs
    (campos vICMSDeson/motDesICMS). Não compara com o SPED porque o registro C170 exportado atualmente pelo
    Domínio não traz esse campo — não há, hoje, com o que comparar ali.</div>
  <footer style="text-align:center;color:var(--ink2);font-size:11px;margin-top:16px">Gerado pelo FiscoCont+ · Liddera | Inteligência em Negócios Ltda</footer>
</div>{_COUNT_JS}{_NFBUSCA}</body></html>"""


# Pesquisa de NF-e nas listas da Conferência ICMS Desonerado: filtra na hora por número, fornecedor, chave, data ou valor
# (ignora acentos, pontos e traços) e mostra quantas notas sobraram e o ICMS desonerado delas.
_NFBUSCA = r"""<style>
.docwrap table{width:100%;border-collapse:collapse;font-size:12.5px}
.docwrap thead th{text-align:left;color:var(--ink2,#64748b);font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:9px 10px;border-bottom:1px solid var(--line,#e5e9f1)}
.docwrap thead th.num,.docwrap td.num{text-align:right}
.docwrap td{padding:8px 10px;border-bottom:1px solid var(--line,#e5e9f1);font-variant-numeric:tabular-nums}
.docwrap tbody tr:hover td{background:rgba(99,102,241,.05)}
.docwrap td:nth-child(4){font-family:ui-monospace,Menlo,Consolas,monospace;font-size:10.5px;color:#475069;word-break:break-all}
.nfbusca{display:flex;align-items:center;gap:10px;margin:4px 0 12px;padding:9px 14px;border:1px solid #dfe3ee;border-radius:12px;background:#f8fafc;
 transition:border-color .2s,box-shadow .2s}
.nfbusca:focus-within{border-color:#e8632b;box-shadow:0 0 0 4px rgba(232,99,43,.14);background:#fff}
.nfbusca input{flex:1;border:0;outline:0;background:transparent;font-size:14px;color:inherit;min-width:120px}
.nfb-ic{opacity:.6}.nfb-cont{font-size:12px;color:#64748b;white-space:nowrap;font-weight:600}
.nfb-vazio{padding:18px;text-align:center;color:#64748b;font-size:13px}
td.nw{white-space:nowrap}
tr.nfb-hit td{background:rgba(232,99,43,.06)}
</style><script>
(function(){
  const norm=t=>String(t||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[.\-\/\s]/g,'');
  const brl=v=>v.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
  document.querySelectorAll('.nfbusca input').forEach(inp=>{
    const id=inp.dataset.alvo,tb=document.getElementById(id),cont=document.getElementById(id+'-cont'),vz=document.getElementById(id+'-vazio');
    if(!tb)return;const linhas=[...tb.rows].map(r=>({r,t:norm(r.textContent)})),total=linhas.length;
    inp.addEventListener('input',()=>{
      const q=norm(inp.value);let n=0,soma=0,temV=false;
      linhas.forEach(({r,t})=>{const ok=!q||t.includes(q);r.hidden=!ok;r.classList.toggle('nfb-hit',ok&&!!q);
        if(ok){n++;if(r.dataset.v!==undefined){temV=true;soma+=parseFloat(r.dataset.v)||0;}}});
      cont.textContent=q?`${n} de ${total} nota(s)`+(temV?` · ICMS desonerado R$ ${brl(soma)}`:''):`${total} nota(s)`;
      vz.hidden=n>0;
    });
  });
})();
</script>"""


_CLASSE_FRETE_LABEL = {
    'compra': 'Custo (revenda/industr.)',
    'uso_consumo': 'Despesa (uso/consumo)',
    'imobilizado': 'Imobilizado',
}
_CLASSE_FRETE_TAG = {'compra': 'custo', 'uso_consumo': 'desp', 'imobilizado': 'imob'}

# CFOPs de compra já sujeitos à Substituição Tributária (dentro do conjunto
# de "compra" já usado no VAF) — o ICMS já foi cobrado antes, então o
# frete vinculado também não gera crédito.
_CFOP_COMPRA_ST = {'1401', '1403', '2401', '2403'}
# CST do ICMS (2 dígitos, já sem o dígito de origem) que indicam operação
# SEM débito de ICMS — isenta, não tributada ou em suspensão.
_CST_NAO_TRIBUTADA = {'40', '41', '50'}
# CST ambíguos p/ decidir sozinho (diferimento, "outras") — pede conferência.
_CST_CONFERIR = {'51', '90'}

def _credito_frete(cfop, csts, misto_cfop):
    """Decide se o ICMS do frete (CT-e) pode ser aproveitado, a partir do
    CFOP e do(s) CST(s) predominante(s) da NF-e referenciada no SPED.
    Regra: o crédito do frete segue a mesma sorte da mercadoria — só é
    creditável se a compra é p/ revenda/industrialização (sem ST) E a
    operação é tributada de fato."""
    if not cfop:
        return 'confira', 'NF-e não encontrada no SPED'
    classe = _classe_cfop(cfop)
    if classe == 'uso_consumo':
        return 'nao', 'Despesa (uso/consumo) — crédito vedado'
    if classe == 'imobilizado':
        return 'ciap', 'Imobilizado — regra do CIAP (crédito em 48 parcelas), não é simples sim/não'
    if classe != 'compra':
        return 'confira', 'CFOP fora da classificação de compra — confira manualmente'
    if misto_cfop:
        return 'confira', 'Nota com CFOPs mistos — confira manualmente'
    if cfop in _CFOP_COMPRA_ST:
        return 'nao', 'Compra com Substituição Tributária — crédito vedado'
    cst_predom = max(csts.items(), key=lambda kv: kv[1])[0] if csts else ''
    misto_cst = len(csts) > 1
    if misto_cst:
        return 'confira', 'Nota com CSTs mistos — confira manualmente'
    if cst_predom in _CST_NAO_TRIBUTADA:
        return 'nao', f'CST {cst_predom} — operação não tributada, sem débito de ICMS'
    if cst_predom in _CST_CONFERIR:
        return 'confira', f'CST {cst_predom} — confira manualmente'
    if not cst_predom:
        return 'confira', 'CST não encontrado — confira manualmente'
    return 'sim', f'CFOP {cfop} · CST {cst_predom} — tributada normalmente'

_CREDITO_TAG = {'sim': 'custo', 'nao': 'desp', 'ciap': 'imob', 'confira': 'na'}
_CREDITO_TXT = {'sim': 'Sim', 'nao': 'Não', 'ciap': 'CIAP (48x)', 'confira': 'Confira'}

def conferencia_frete(sped, xml_paths):
    """Classificação de Frete: cruza cada CT-e com a(s) NF-e(s) que ele
    referencia no rodapé, usando o CFOP e o CST já escriturados no SPED
    daquela nota, pra sugerir se o frete é Custo (revenda/industrialização),
    Despesa (uso/consumo) ou Imobilizado — e se o ICMS do próprio frete pode
    ser aproveitado como crédito — em vez de abrir CT-e por CT-e no Domínio
    pra descobrir manualmente."""
    cfop_idx = sped.get('cfop_por_chave', {})
    cst_idx = sped.get('cst_por_chave', {})
    entradas_idx = sped.get('entradas_index', {})
    linhas = []
    nao_cte = 0
    for p in xml_paths:
        c = parse_cte(p)
        if not c['is_cte']:
            nao_cte += 1
            continue
        nfes = []
        for chv in c['nfes_ref']:
            cfops = cfop_idx.get(chv, {})
            csts = cst_idx.get(chv, {})
            ent = entradas_idx.get(chv, {})
            predominante = max(cfops.items(), key=lambda kv: kv[1])[0] if cfops else ''
            misto = len(cfops) > 1
            classe = _classe_cfop(predominante) if predominante else ''
            label = _CLASSE_FRETE_LABEL.get(classe, 'Não identificado — confira manualmente')
            credito, credito_motivo = _credito_frete(predominante, csts, misto)
            nfes.append({
                'chave': chv, 'fornecedor': ent.get('fornecedor', ''),
                'valor': ent.get('vl', 0.0), 'cfop': predominante,
                'misto': misto, 'classe': classe, 'label': label,
                'credito': credito, 'credito_motivo': credito_motivo,
            })
        linhas.append({**c, 'nfes': nfes})

    qtd_custo = sum(1 for l in linhas for n in l['nfes'] if n['classe'] == 'compra')
    qtd_despesa = sum(1 for l in linhas for n in l['nfes'] if n['classe'] == 'uso_consumo')
    qtd_imob = sum(1 for l in linhas for n in l['nfes'] if n['classe'] == 'imobilizado')
    qtd_confuso = sum(1 for l in linhas for n in l['nfes'] if not n['classe'])
    qtd_sem_ref = sum(1 for l in linhas if not l['nfes'])
    qtd_credito_sim = sum(1 for l in linhas for n in l['nfes'] if n['credito'] == 'sim')
    qtd_credito_nao = sum(1 for l in linhas for n in l['nfes'] if n['credito'] == 'nao')

    return {
        'empresa': sped.get('empresa', {}),
        'ctes': linhas,
        'qtd_ctes': len(linhas),
        'valor_total_frete': round(sum(c['vprest'] for c in linhas), 2),
        'qtd_custo': qtd_custo, 'qtd_despesa': qtd_despesa, 'qtd_imobilizado': qtd_imob,
        'qtd_nao_identificado': qtd_confuso, 'qtd_sem_referencia': qtd_sem_ref,
        'qtd_credito_sim': qtd_credito_sim, 'qtd_credito_nao': qtd_credito_nao,
        'nao_cte': nao_cte,
    }


def gerar_frete_html(cf):
    md = cf['empresa']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''

    alerta_html = ''
    if cf.get('nao_cte'):
        alerta_html = f"""<div class="alerta-oe">
          <div class="alerta-oe-t">⚠ Erro: {cf['nao_cte']} arquivo(s) que não são CT-e foram importados</div>
          <div class="alerta-oe-s">A <b>Classificação de Frete</b> é exclusiva para XMLs de <b>CT-e</b>. Esses arquivos
          ficaram <b>de fora</b> do cálculo — confira se selecionou a pasta certa.</div>
        </div>"""

    rows = ''
    for c in cf['ctes']:
        base = (f'<td>{_esc(c["data"])}</td><td>{_esc(c["nct"])}</td><td>{_esc(c["transportadora"])[:34]}</td>'
                f'<td>R$ {_brl(c["vprest"])}</td><td>{_esc(c["cst"]) or "—"}</td>')
        if not c['nfes']:
            rows += f'<tr>{base}<td colspan="5" style="color:var(--ink2)">Nenhuma NF-e referenciada no CT-e</td></tr>'
        for n in c['nfes']:
            tagcls = _CLASSE_FRETE_TAG.get(n['classe'], 'na')
            aviso_misto = ' <span style="color:var(--warn);font-size:10.5px">· CFOPs mistos, confira</span>' if n['misto'] else ''
            credtag = _CREDITO_TAG.get(n['credito'], 'na')
            credtxt = _CREDITO_TXT.get(n['credito'], '—')
            rows += (f'<tr>{base}<td>{_esc(n["fornecedor"])[:30] or "—"}</td>'
                      f'<td>{_esc(n["cfop"]) or "—"}{aviso_misto}</td>'
                      f'<td>R$ {_brl(n["valor"])}</td>'
                      f'<td><span class="tag {tagcls}">{_esc(n["label"])}</span></td>'
                      f'<td><span class="tag {credtag}" title="{_esc(n["credito_motivo"])}">{_esc(credtxt)}</span></td></tr>')

    if not cf['ctes']:
        corpo = '<div class="emptyok">Nenhum CT-e válido encontrado na pasta importada.</div>'
    else:
        # rosca 1: Custo x Despesa x Imobilizado x Nao identificado (por qtd de NF-e cruzadas)
        segs_cls = [('Custo (revenda/industr.)', cf['qtd_custo'], '#0ea472'),
                    ('Despesa (uso/consumo)', cf['qtd_despesa'], '#d4711a'),
                    ('Imobilizado', cf['qtd_imobilizado'], '#3a7bd5'),
                    ('Não identificado', cf['qtd_nao_identificado'], '#c7cbe8')]
        segs_cls = [s for s in segs_cls if s[1] > 0]
        arcs_cls = _donut(segs_cls, is_money=False) if segs_cls else ''
        leg_cls = ''.join(
            f'<div class="lg"><span class="dot" style="background:{c}"></span>{_esc(l)}<b>{v}</b></div>'
            for l, v, c in segs_cls)

        # rosca 2: Com credito x Sem credito (por qtd de NF-e cruzadas com CFOP identificado)
        segs_cred = [('Com crédito de ICMS', cf['qtd_credito_sim'], '#0ea472'),
                     ('Sem crédito', cf['qtd_credito_nao'], '#e23d4c')]
        segs_cred = [s for s in segs_cred if s[1] > 0]
        arcs_cred = _donut(segs_cred, is_money=False) if segs_cred else ''
        leg_cred = ''.join(
            f'<div class="lg"><span class="dot" style="background:{c}"></span>{_esc(l)}<b>{v}</b></div>'
            for l, v, c in segs_cred)

        graficos = ''
        if segs_cls or segs_cred:
            graficos = '<div class="dz-grid2 sec" style="animation-delay:.15s">'
            if segs_cls:
                graficos += f"""<div class="card dz-donut-card"><h3><span class="dot"></span>Custo × Despesa × Imobilizado</h3>
                  <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
                    <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_cls}</svg></div>
                    <div class="legend">{leg_cls}</div></div></div>"""
            if segs_cred:
                graficos += f"""<div class="card dz-donut-card"><h3><span class="dot"></span>Crédito de ICMS no frete</h3>
                  <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
                    <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_cred}</svg></div>
                    <div class="legend">{leg_cred}</div></div></div>"""
            graficos += '</div>'

        corpo = f"""
  <div class="cstats sec" style="animation-delay:.1s">
    <div class="cstat t"><div class="v cnt" data-t="{cf['qtd_ctes']}" data-int="1">0</div><div class="l">CT-e analisados</div></div>
    <div class="cstat"><div class="v" style="font-size:20px">R$ {_brl(cf['valor_total_frete'])}</div><div class="l">Valor total do frete</div></div>
    <div class="cstat ok"><div class="v cnt" data-t="{cf['qtd_custo']}" data-int="1">0</div><div class="l">Custo (revenda/industr.)</div></div>
    <div class="cstat d"><div class="v cnt" data-t="{cf['qtd_despesa']}" data-int="1">0</div><div class="l">Despesa (uso/consumo)</div></div>
    <div class="cstat"><div class="v cnt" data-t="{cf['qtd_imobilizado']}" data-int="1">0</div><div class="l">Imobilizado</div></div>
    <div class="cstat ok"><div class="v cnt" data-t="{cf['qtd_credito_sim']}" data-int="1">0</div><div class="l">Frete c/ crédito de ICMS</div></div>
    <div class="cstat f"><div class="v cnt" data-t="{cf['qtd_credito_nao']}" data-int="1">0</div><div class="l">Frete sem crédito</div></div>
    <div class="cstat f"><div class="v cnt" data-t="{cf['qtd_nao_identificado']}" data-int="1">0</div><div class="l">Não identificado</div></div>
  </div>
  {graficos}
  <div class="card sec docwrap" style="animation-delay:.2s"><h3><span class="dot"></span>CT-e × NF-e referenciada</h3>
    <table><thead><tr><th>Data</th><th>Nº CT-e</th><th>Transportadora</th><th>Valor frete</th><th>CST</th>
      <th>Fornecedor (NF-e)</th><th>CFOP</th><th>Valor NF-e</th><th>Classificação sugerida</th><th>Crédito ICMS no CT-e</th></tr></thead>
      <tbody>{rows}</tbody></table></div>"""

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Classificação de Frete · {_esc(md.get('empresa',''))}</title>
<style>{_CSS}</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>FiscoCont+ · Módulo Fiscal</b><div>Classificação de Frete (CT-e) · Custo × Despesa × Imobilizado</div></div>
    <span class="tagint">uso interno do escritório</span></header>
  {alerta_html}
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(md.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(md.get('cnpj',''))} · {_esc(md.get('periodo',''))}</div>
  </div></div>
  {corpo}
  <div class="nota" style="margin-top:16px">A classificação Custo/Despesa/Imobilizado é sugerida a partir do CFOP já escriturado
    no SPED para a NF-e referenciada no CT-e — a mesma lógica já usada no cálculo do VAF Fiscal. O <b>Crédito ICMS no CT-e</b>
    segue a mesma sorte da mercadoria: só é "Sim" quando a compra é para revenda/industrialização, SEM Substituição Tributária
    e com CST indicando operação tributada; é "Não" para despesa, ST ou operação isenta/não tributada/suspensa; Imobilizado
    segue a regra própria do CIAP (crédito em 48 parcelas). Não altera nada no Domínio; confirme antes de aplicar,
    principalmente onde aparecer "CFOPs/CSTs mistos", "Confira" ou "Não identificado".</div>
  <footer style="text-align:center;color:var(--ink2);font-size:11px;margin-top:16px">Gerado pelo FiscoCont+ · Liddera | Inteligência em Negócios Ltda</footer>
</div>{_COUNT_JS}</body></html>"""


# --------------------------------------------------------------------------- #
# Auditor de Classificação Fiscal (CFOP × CST, item trocando de classe, combustível × NCM)
# --------------------------------------------------------------------------- #

# As 4 regras confirmadas: (CFOPs, CSTs incoerentes com esses CFOPs, motivo)
_REGRAS_CFOP_CST = [
    ({'1403', '2403'}, {'00'}, 'CFOP indica compra com Substituição Tributária, mas CST 00 (tributada integralmente) não reflete isso'),
    ({'1101', '2101'}, {'60'}, 'CST 60 indica ICMS já retido por ST, mas o CFOP não indica compra com ST'),
    ({'1102', '2102'}, {'60'}, 'CST 60 indica ICMS já retido por ST, mas o CFOP não indica compra com ST'),
]
_CFOP_USO_CONSUMO_ALVO = {'1556', '2556'}
_CST_USO_CONSUMO_ESPERADO = '90'

def _checar_cfop_cst(cfop, cst):
    for cfops, csts_incoerentes, motivo in _REGRAS_CFOP_CST:
        if cfop in cfops and cst in csts_incoerentes:
            return motivo
    if cfop in _CFOP_USO_CONSUMO_ALVO and cst and cst != _CST_USO_CONSUMO_ESPERADO:
        return f'Uso/consumo (CFOP {cfop}) costuma vir com CST 90 — este item veio com CST {cst}, vale conferir'
    return None

def _eh_combustivel_ncm(ncm):
    n = (ncm or '').replace('.', '')
    return n.startswith('2710') or n.startswith('2711')

# Combustível tem CFOPs próprios e específicos — tanto pra quem consome (posto
# usando pra frota própria etc.) quanto pra quem revende (posto de gasolina):
#   1653/2653 = compra de combustível/lubrificante PARA CONSUMO
#   1652/2652 = compra de combustível/lubrificante PARA COMERCIALIZAÇÃO (revenda)
# Não existe CFOP "genérico" correto pra combustível — nem o de uso/consumo
# comum (1556/2556) nem o de revenda comum (1101/1102) servem; combustível
# sempre deveria estar em um desses 4 códigos específicos. Qualquer outro CFOP
# junto de um NCM de combustível é sinalizado.
# (Nas SAÍDAS — não analisadas aqui, só entradas — os específicos são
# 5655/6655 e 5656/6656; guardado de referência pra um módulo futuro.)
_CFOP_COMBUSTIVEL_VALIDOS = {'1652', '1653', '2652', '2653'}
# Esses 4 são tentativas de lançar combustível como consumo final com o CFOP
# errado (genérico de uso/consumo, ou de uso/consumo com ST) — nesse caso a
# mensagem já aponta direto o CFOP certo (1653/2653), sem ambiguidade com revenda.
_CFOP_COMBUSTIVEL_CONSUMO_ERRADO = {'1556', '1407', '2556', '2407'}

def _checar_combustivel(cfop, ncm):
    if not _eh_combustivel_ncm(ncm):
        return None
    if cfop in _CFOP_COMBUSTIVEL_VALIDOS:
        return None
    if cfop in _CFOP_COMBUSTIVEL_CONSUMO_ERRADO:
        return f'NCM {ncm} é combustível para consumo final — o CFOP correto é 1653/2653, não {cfop}'
    return f'NCM {ncm} é de combustível — confira se é consumo (CFOP 1653/2653) ou revenda (1652/2652); veio com {cfop}'

def _analisar_mesmo_item(itens_c170):
    por_item = {}
    for it in itens_c170:
        por_item.setdefault(it['cod_item'], []).append(it)
    inconsistentes = []
    for cod_item, lista in sorted(por_item.items()):
        classes = {_classe_cfop(x['cfop']) for x in lista}
        classes_relevantes = classes & {'compra', 'uso_consumo', 'imobilizado'}
        if len(classes_relevantes) > 1:
            inconsistentes.append({
                'cod_item': cod_item, 'ocorrencias': lista,
                'classes': sorted(classes_relevantes),
                'valor_total': round(sum(x['valor'] for x in lista), 2),
            })
    return inconsistentes

_CFOP_REMESSA_VENDA_EXTERNA = {'5904', '6904'}
_CFOP_RETORNO_REMESSA_VENDA_EXTERNA = {'1904', '2904'}
_CFOP_VENDA_CANDIDATA_REMESSA = {'5104', '6104', '5102', '6102', '5405', '6403'}

def _dt_sort(dt_br):
    """'dd/mm/yyyy' -> 'yyyymmdd', só pra ordenar/comparar datas em string."""
    p = (dt_br or '').split('/')
    return f'{p[2]}{p[1]}{p[0]}' if len(p) == 3 else ''

def _conferencia_remessa_retorno(sped):
    """4ª checagem do Auditor: Remessa para venda fora do estabelecimento
    (CFOP 5904/6904) × Retorno da remessa (1904/2904) × Vendas emitidas no
    intervalo entre as duas (5104/6104/5102/6102/5405/6403). Remessa deveria
    = Retorno + Vendas do intervalo — sobrando diferença, é mercadoria que
    não voltou nem virou venda registrada. Achado real que validou essa regra
    (SPED conferido em set/2026): remessa de R$84.737,64, retorno de só
    R$14.749,17, vendas no intervalo de R$44.850,07 — R$25.138,40 sem
    explicação.

    Casa cada Remessa com o próximo Retorno do MESMO participante (assume que
    não há 2 remessas simultâneas em aberto pro mesmo participante — cenário
    mais comum). Vendas entram na soma pela DATA, dentro da janela
    remessa→retorno — não pelo participante, porque a venda vai pro cliente
    final, não pro participante genérico usado na remessa/retorno.

    LIMITAÇÃO avisada no próprio relatório: a venda decorrente da remessa sai
    pelo MESMO CFOP da venda normal de balcão (não tem CFOP próprio) — então
    "vendas no intervalo" pode incluir venda sem relação com essa remessa
    específica. Isso faz a divergência calculada ser um PISO: a real pode ser
    maior, nunca menor. Remessa sem retorno dentro deste SPED fica marcada
    como 'em_aberto' (pode ser ciclo ainda não fechado, ou retorno cai num
    mês seguinte fora deste arquivo) — não entra como divergência."""
    saidas_idx = sped.get('saidas_index', {})
    entradas_idx = sped.get('entradas_index', {})
    cfop_c190 = sped.get('cfop_c190_por_chave', {})

    remessas, retornos, vendas = [], [], []
    for chave, pares in cfop_c190.items():
        s = saidas_idx.get(chave)
        e = entradas_idx.get(chave)
        val_remessa = sum(v for c, v in pares if c in _CFOP_REMESSA_VENDA_EXTERNA)
        val_retorno = sum(v for c, v in pares if c in _CFOP_RETORNO_REMESSA_VENDA_EXTERNA)
        val_venda = sum(v for c, v in pares if c in _CFOP_VENDA_CANDIDATA_REMESSA)
        if val_remessa and s:
            remessas.append({'chave': chave, 'cod_part': s['cod_part'], 'participante': s['cliente'],
                              'num': s['num'], 'data': s['dt'], 'valor': round(val_remessa, 2)})
        if val_retorno and e:
            retornos.append({'chave': chave, 'cod_part': e['cod_part'], 'participante': e['fornecedor'],
                              'num': e['num'], 'data': e['dt'], 'valor': round(val_retorno, 2)})
        if val_venda and s:
            vendas.append({'chave': chave, 'num': s['num'], 'data': s['dt'], 'cliente': s['cliente'],
                            'valor': round(val_venda, 2)})

    remessas.sort(key=lambda r: _dt_sort(r['data']))
    retornos_por_part = {}
    for r in retornos:
        retornos_por_part.setdefault(r['cod_part'], []).append(r)
    for lst in retornos_por_part.values():
        lst.sort(key=lambda r: _dt_sort(r['data']))

    ciclos = []
    usados = set()
    for rem in remessas:
        candidatos = [r for r in retornos_por_part.get(rem['cod_part'], [])
                      if _dt_sort(r['data']) >= _dt_sort(rem['data']) and r['chave'] not in usados]
        ret = candidatos[0] if candidatos else None
        if ret:
            usados.add(ret['chave'])
            ini, fim = _dt_sort(rem['data']), _dt_sort(ret['data'])
            vendas_periodo = [v for v in vendas if ini <= _dt_sort(v['data']) <= fim]
            total_vendido = round(sum(v['valor'] for v in vendas_periodo), 2)
            esperado = round(rem['valor'] - ret['valor'], 2)
            diferenca = round(esperado - total_vendido, 2)
            ciclos.append({
                'participante': rem['participante'], 'cod_part': rem['cod_part'],
                'remessa': rem, 'retorno': ret,
                'vendas_periodo': vendas_periodo, 'total_vendido': total_vendido,
                'esperado_vendido': esperado, 'diferenca': diferenca,
                'divergente': abs(diferenca) > 0.01, 'em_aberto': False,
            })
        else:
            ciclos.append({
                'participante': rem['participante'], 'cod_part': rem['cod_part'],
                'remessa': rem, 'retorno': None,
                'vendas_periodo': [], 'total_vendido': 0.0,
                'esperado_vendido': None, 'diferenca': None, 'divergente': False,
                'em_aberto': True,
            })
    return ciclos

def conferencia_classificacao(sped):
    """Auditor de Classificação Fiscal: 4 checagens dentro do próprio SPED,
    sem precisar de XML nenhum — (1) CFOP × CST incoerentes; (2) o mesmo
    produto entrando ora como revenda, ora como uso/consumo/imobilizado no
    mesmo período; (3) NCM de combustível cujo CFOP não é uso/consumo;
    (4) Remessa para venda fora do estabelecimento × Retorno × Vendas do
    intervalo."""
    itens = sped.get('itens_c170', [])
    ncm_idx = sped.get('ncm_por_item', {})
    entradas_idx = sped.get('entradas_index', {})
    produtos = sped.get('produtos', {})

    viol_cfop_cst = []
    viol_combustivel = []
    for it in itens:
        ent = entradas_idx.get(it['chave'], {})
        base = {**it, 'fornecedor': ent.get('fornecedor', ''), 'data': ent.get('dt', ''),
                'descricao': produtos.get(it['cod_item'], '')}
        motivo1 = _checar_cfop_cst(it['cfop'], it['cst'])
        if motivo1:
            viol_cfop_cst.append({**base, 'motivo': motivo1})
        ncm = ncm_idx.get(it['cod_item'], '')
        motivo3 = _checar_combustivel(it['cfop'], ncm)
        if motivo3:
            viol_combustivel.append({**base, 'ncm': ncm, 'motivo': motivo3})

    mesmo_item = _analisar_mesmo_item(itens)
    for g in mesmo_item:
        g['descricao'] = produtos.get(g['cod_item'], '')
        for oc in g['ocorrencias']:
            ent = entradas_idx.get(oc['chave'], {})
            oc['num'] = ent.get('num', '')
            oc['fornecedor'] = ent.get('fornecedor', '')
            oc['data'] = ent.get('dt', '')

    remessa_retorno = _conferencia_remessa_retorno(sped)
    viol_remessa_retorno = [c for c in remessa_retorno if c.get('divergente')]

    return {
        'empresa': sped.get('empresa', {}),
        'total_itens': len(itens),
        'viol_cfop_cst': viol_cfop_cst,
        'qtd_cfop_cst': len(viol_cfop_cst),
        'mesmo_item': mesmo_item,
        'qtd_mesmo_item': len(mesmo_item),
        'viol_combustivel': viol_combustivel,
        'qtd_combustivel': len(viol_combustivel),
        'remessa_retorno': remessa_retorno,
        'viol_remessa_retorno': viol_remessa_retorno,
        'qtd_remessa_retorno': len(viol_remessa_retorno),
    }

_CLASSE_TXT = {'compra': 'Revenda/industr.', 'uso_consumo': 'Uso/consumo', 'imobilizado': 'Imobilizado'}
_CLASSE_TAG2 = {'compra': 'custo', 'uso_consumo': 'desp', 'imobilizado': 'imob'}

def gerar_classificacao_html(cf):
    md = cf['empresa']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    total_ocorrencias = cf['qtd_cfop_cst'] + cf['qtd_mesmo_item'] + cf['qtd_combustivel'] + cf['qtd_remessa_retorno']
    score = round((1 - total_ocorrencias / cf['total_itens']) * 100, 1) if cf['total_itens'] else 100.0
    score_color = '#0ea472' if score >= 90 else ('#d4711a' if score >= 75 else '#e23d4c')
    score_color_light = '#3ddb9e' if score >= 90 else ('#f2a552' if score >= 75 else '#f2798a')
    score_bg = 'rgba(14,164,114,.18)' if score >= 90 else ('rgba(212,113,26,.18)' if score >= 75 else 'rgba(226,61,76,.18)')
    score_label = 'Excelente' if score >= 90 else ('Atenção' if score >= 75 else 'Crítico')

    rows_cc = ''.join(
        f'<tr><td>{_esc(x["data"])}</td><td>{_esc(x["fornecedor"])[:28] or "—"}</td>'
        f'<td>{_esc(x["cod_item"])} {("· " + _esc(x["descricao"])[:26]) if x["descricao"] else ""}</td>'
        f'<td>{_esc(x["cfop"])}</td><td>{_esc(x["cst"]) or "—"}</td>'
        f'<td>R$ {_brl(x["valor"])}</td><td style="color:var(--warn);font-size:12px">{_esc(x["motivo"])}</td></tr>'
        for x in cf['viol_cfop_cst'])
    tbl_cc = (f'<table><thead><tr><th>Data</th><th>Fornecedor</th><th>Item</th><th>CFOP</th><th>CST</th>'
              f'<th>Valor</th><th>Incoerência</th></tr></thead><tbody>{rows_cc}</tbody></table>') if rows_cc \
              else '<div class="emptyok">✓ Nenhuma incoerência de CFOP × CST encontrada.</div>'

    rows_mi = ''
    for g in cf['mesmo_item']:
        ocs = ''.join(
            f'<tr><td>{_esc(o.get("data",""))}</td><td>{_esc(o.get("fornecedor",""))[:28] or "—"}</td>'
            f'<td>{_esc(o.get("num","")) or "—"}</td><td>{_esc(o["cfop"])}</td>'
            f'<td><span class="tag {_CLASSE_TAG2.get(_classe_cfop(o["cfop"]),"na")}">{_esc(_CLASSE_TXT.get(_classe_cfop(o["cfop"]),"?"))}</span></td>'
            f'<td>R$ {_brl(o["valor"])}</td></tr>' for o in g['ocorrencias'])
        rows_mi += (f'<tr><td colspan="6" style="background:#f7f8fc;font-weight:700;padding-top:14px">'
                    f'{_esc(g["cod_item"])}{(" · " + _esc(g["descricao"])) if g["descricao"] else ""} '
                    f'<span style="font-weight:400;color:var(--ink2)">— apareceu como {", ".join(_CLASSE_TXT.get(c,c) for c in g["classes"])} '
                    f'no mesmo SPED, total R$ {_brl(g["valor_total"])}</span></td></tr>{ocs}')
    tbl_mi = (f'<table><thead><tr><th>Data</th><th>Fornecedor</th><th>Documento</th><th>CFOP</th><th>Classificação</th><th>Valor</th></tr></thead>'
              f'<tbody>{rows_mi}</tbody></table>') if rows_mi \
              else '<div class="emptyok">✓ Nenhum item mudou de classificação dentro deste SPED.</div>'

    rows_cb = ''.join(
        f'<tr><td>{_esc(x["data"])}</td><td>{_esc(x["fornecedor"])[:28] or "—"}</td>'
        f'<td>{_esc(x["cod_item"])} {("· " + _esc(x["descricao"])[:26]) if x["descricao"] else ""}</td>'
        f'<td>{_esc(x["ncm"])}</td><td>{_esc(x["cfop"])}</td>'
        f'<td>R$ {_brl(x["valor"])}</td></tr>'
        for x in cf['viol_combustivel'])
    tbl_cb = (f'<table><thead><tr><th>Data</th><th>Fornecedor</th><th>Item</th><th>NCM</th><th>CFOP</th>'
              f'<th>Valor</th></tr></thead><tbody>{rows_cb}</tbody></table>') if rows_cb \
              else '<div class="emptyok">✓ Nenhum item de combustível fora do padrão de uso/consumo.</div>'

    def _badge_rr(c):
        if c.get('em_aberto'):
            return '<span class="badge" style="background:rgba(212,113,26,.15);color:#d4711a">em aberto</span>'
        if c['divergente']:
            return '<span class="badge" style="background:rgba(226,61,76,.15);color:#e23d4c">divergente</span>'
        return '<span class="badge" style="background:rgba(14,164,114,.15);color:#0ea472">ok</span>'

    def _linha_rr(c):
        ret = c['retorno']
        sub = 'style="color:var(--ink2);font-size:11px"'
        ret_html = (f'{_esc(ret["data"])}<br><span {sub}>NF {_esc(ret["num"])} · R$ {_brl(ret["valor"])}</span>'
                    if ret else f'<span {sub}>— sem retorno neste SPED</span>')
        esperado_html = f'R$ {_brl(c["esperado_vendido"])}' if c['esperado_vendido'] is not None else '—'
        dif_html = f'R$ {_brl(c["diferenca"])}' if c['diferenca'] is not None else '—'
        dif_style = 'font-weight:700;color:var(--warn)' if c.get('divergente') else 'font-weight:700'
        qtd_notas = len({v['chave'] for v in c['vendas_periodo']})
        return (f'<tr><td>{_esc(c["participante"])[:26]}</td>'
                f'<td>{_esc(c["remessa"]["data"])}<br><span {sub}>NF {_esc(c["remessa"]["num"])} · R$ {_brl(c["remessa"]["valor"])}</span></td>'
                f'<td>{ret_html}</td>'
                f'<td>{qtd_notas} nota(s)<br><span {sub}>R$ {_brl(c["total_vendido"])}</span></td>'
                f'<td>{esperado_html}</td>'
                f'<td style="{dif_style}">{dif_html}</td>'
                f'<td>{_badge_rr(c)}</td></tr>')

    rows_rr = ''.join(_linha_rr(c) for c in cf['remessa_retorno'])
    tbl_rr = (f'<table><thead><tr><th>Participante</th><th>Remessa (5904/6904)</th><th>Retorno (1904/2904)</th>'
              f'<th>Vendas no intervalo</th><th>Deveria ter vendido</th><th>Diferença</th><th>Status</th></tr></thead>'
              f'<tbody>{rows_rr}</tbody></table>') if rows_rr \
              else '<div class="emptyok">✓ Nenhuma Remessa para venda fora do estabelecimento (CFOP 5904/6904) neste SPED.</div>'

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Auditor de Classificação Fiscal · {_esc(md.get('empresa',''))}</title>
<style>{_CSS}
.audit-grid{{display:grid;grid-template-columns:1fr 1.4fr;gap:16px;margin-bottom:16px}}
.gauge-card{{background:linear-gradient(160deg,var(--navy),#2b3a72);border-radius:16px;padding:24px 26px;
  color:#fff;box-shadow:0 12px 30px rgba(31,42,90,.22)}}
.gauge-title{{font-size:12px;font-weight:800;letter-spacing:.6px;text-transform:uppercase;color:#c7cbe8;margin-bottom:14px}}
.gauge-row{{display:flex;align-items:baseline;gap:10px;margin-bottom:16px;flex-wrap:wrap}}
.gauge-score{{font-size:44px;font-weight:800;line-height:1}}
.gauge-score .gauge-pct{{font-size:19px;font-weight:700;color:#c7cbe8}}
.gauge-badge{{font-size:12px;font-weight:800;padding:5px 12px;border-radius:999px}}
.gauge-track{{background:rgba(255,255,255,.12);border-radius:999px;height:24px;overflow:hidden}}
.gauge-fill{{height:100%;border-radius:999px;width:0%;transition:none}}
.gauge-scale{{display:flex;justify-content:space-between;font-size:11px;color:#8b95bd;margin-top:8px}}
.gauge-sub{{font-size:12px;color:#c7cbe8;margin-top:14px;text-align:center}}
.audit-checks{{display:grid;grid-template-rows:repeat(4,1fr);gap:12px}}
.achk{{display:flex;align-items:center;gap:16px;background:#fff;border-radius:14px;padding:14px 20px;
  box-shadow:0 4px 14px rgba(31,42,90,.06);border-left:5px solid var(--c)}}
.achk .num{{font-size:26px;font-weight:800;color:var(--c);min-width:44px;text-align:center}}
.achk .txt b{{display:block;font-size:14px;color:var(--navy)}}
.achk .txt span{{font-size:11.5px;color:var(--ink2)}}
.achk .badge{{margin-left:auto;font-size:10.5px;font-weight:700;padding:5px 10px;border-radius:999px;
  background:color-mix(in srgb, var(--c) 15%, white);color:var(--c);white-space:nowrap}}
@media(max-width:820px){{.audit-grid{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>FiscoCont+ · Módulo Fiscal</b><div>Auditor de Classificação Fiscal · CFOP × CST, itens, combustível e remessa/retorno</div></div>
    <span class="tagint">uso interno do escritório</span></header>
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(md.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(md.get('cnpj',''))} · {_esc(md.get('periodo',''))}</div>
  </div></div>
  <div class="audit-grid sec" style="animation-delay:.1s">
    <div class="gauge-card">
      <div class="gauge-title">Índice de Conformidade</div>
      <div class="gauge-row">
        <span class="gauge-score"><span class="gauge-num" data-target="{score}">0,0</span><span class="gauge-pct">%</span></span>
        <span class="gauge-badge" style="background:{score_bg};color:{score_color}">{score_label}</span>
      </div>
      <div class="gauge-track"><div class="gauge-fill" id="gaugeFill" style="background:linear-gradient(90deg,{score_color},{score_color_light})"></div></div>
      <div class="gauge-scale"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div>
      <div class="gauge-sub">{cf['total_itens']} itens analisados · {total_ocorrencias} ocorrência(s) no total</div>
    </div>
    <div class="audit-checks">
      <div class="achk" style="--c:{'#0ea472' if cf['qtd_cfop_cst'] == 0 else '#d4711a'}">
        <div class="num cnt" data-t="{cf['qtd_cfop_cst']}" data-int="1">0</div>
        <div class="txt"><b>CFOP × CST incoerentes</b><span>Combinações que não fazem sentido juntas</span></div>
        <div class="badge">{'ok' if cf['qtd_cfop_cst'] == 0 else 'revisar'}</div>
      </div>
      <div class="achk" style="--c:{'#0ea472' if cf['qtd_mesmo_item'] == 0 else '#d4711a'}">
        <div class="num cnt" data-t="{cf['qtd_mesmo_item']}" data-int="1">0</div>
        <div class="txt"><b>Itens com classificação inconsistente</b><span>Mesmo produto, CFOPs diferentes no período</span></div>
        <div class="badge">{'ok' if cf['qtd_mesmo_item'] == 0 else 'revisar'}</div>
      </div>
      <div class="achk" style="--c:{'#0ea472' if cf['qtd_combustivel'] == 0 else '#e23d4c'}">
        <div class="num cnt" data-t="{cf['qtd_combustivel']}" data-int="1">0</div>
        <div class="txt"><b>Combustível fora do padrão</b><span>NCM de combustível com CFOP incorreto</span></div>
        <div class="badge">{'ok' if cf['qtd_combustivel'] == 0 else 'atenção'}</div>
      </div>
      <div class="achk" style="--c:{'#0ea472' if cf['qtd_remessa_retorno'] == 0 else '#e23d4c'}">
        <div class="num cnt" data-t="{cf['qtd_remessa_retorno']}" data-int="1">0</div>
        <div class="txt"><b>Remessa × Retorno × Vendas</b><span>Venda fora do estabelecimento que não fechou a conta</span></div>
        <div class="badge">{'ok' if cf['qtd_remessa_retorno'] == 0 else 'atenção'}</div>
      </div>
    </div>
  </div>
  <div class="card sec docwrap" style="animation-delay:.15s"><h3><span class="dot"></span>CFOP × CST incoerentes</h3>{tbl_cc}</div>
  <div class="card sec docwrap" style="animation-delay:.2s;margin-top:14px"><h3><span class="dot"></span>Mesmo item, classificação diferente no período</h3>{tbl_mi}</div>
  <div class="card sec docwrap" style="animation-delay:.25s;margin-top:14px"><h3><span class="dot"></span>Combustível (NCM 2710/2711) fora dos CFOPs específicos</h3>{tbl_cb}</div>
  <div class="card sec docwrap" style="animation-delay:.3s;margin-top:14px"><h3><span class="dot"></span>Remessa para venda fora do estabelecimento × Retorno × Vendas do intervalo</h3>{tbl_rr}</div>
  <div class="nota" style="margin-top:16px">As 4 checagens usam só o que já está no SPED (sem precisar de XML). A checagem de combustível espera
    o CFOP específico de combustível, seja pra consumo (1653/2653) ou pra revenda (1652/2652, caso de posto de gasolina) —
    qualquer outro CFOP (inclusive revenda genérica) é sinalizado, já que combustível deveria sempre usar um desses 4 códigos.
    "Mesmo item, classificação diferente" pode ser legítimo (o item às vezes é usado de um jeito, às vezes de outro) — sinalizamos
    pra vocês confirmarem, não é necessariamente erro. Na checagem de Remessa × Retorno × Vendas: como a venda decorrente da
    remessa sai pelo mesmo CFOP da venda normal (não tem CFOP próprio), a soma de "vendas no intervalo" pode incluir venda sem
    relação com aquela remessa específica — isso faz a diferença mostrada ser um PISO, a divergência real pode ser maior, nunca
    menor. Remessa sem retorno dentro deste SPED aparece como "em aberto" (ciclo ainda não fechado, ou retorno cai num mês
    seguinte fora deste arquivo) e não conta como divergência. Não altera nada no Domínio.</div>
  <footer style="text-align:center;color:var(--ink2);font-size:11px;margin-top:16px">Gerado pelo FiscoCont+ · Liddera | Inteligência em Negócios Ltda</footer>
</div>{_COUNT_JS}
<script>
(function(){{
  var fill = document.getElementById('gaugeFill');
  var numEl = document.querySelector('.gauge-num');
  if (!fill) return;
  var scoreTarget = parseFloat((numEl && numEl.dataset.target) || '0');
  var t0 = performance.now();
  var upDur = 650, holdDur = 180, downDur = 750;
  function easeOutCubic(t){{ return 1 - Math.pow(1 - t, 3); }}
  function fmt(v){{ return v.toLocaleString('pt-BR', {{minimumFractionDigits:1, maximumFractionDigits:1}}); }}
  function tick(now){{
    var el = now - t0, val;
    if (el < upDur) {{
      val = 100 * easeOutCubic(el / upDur);
    }} else if (el < upDur + holdDur) {{
      val = 100;
    }} else if (el < upDur + holdDur + downDur) {{
      var p = (el - upDur - holdDur) / downDur;
      val = 100 + (scoreTarget - 100) * easeOutCubic(p);
    }} else {{
      val = scoreTarget;
    }}
    fill.style.width = val + '%';
    if (numEl) numEl.textContent = fmt(val);
    if (el < upDur + holdDur + downDur) requestAnimationFrame(tick);
  }}
  requestAnimationFrame(tick);
}})();
</script>
</body></html>"""


def _tabela_pendencias_paginada(faltantes, divergencias, campo_nome_chave, vazio_msg, col_doc, col_nome):
    """Monta a tabela de Faltantes+Divergências PAGINADA via JS (200 por página)
    — achado real: com milhares de linhas (ex.: 11 mil XMLs de saída sem SPED
    correspondente), montar tudo de uma vez como HTML deixava o relatório
    demorando vários segundos só pra abrir. Mesmo padrão já usado e testado no
    visualizador de SPED (que caiu de 8,4s pra 0,17s com essa técnica)."""
    linhas = [
        [ 'Faltante', x.get('data') or '—', x['nnf'], (x[campo_nome_chave] or '')[:40],
          x['chave'], _brl(x['vnf']), '—', 'não escriturada' + (' (autorizada)' if x.get('sit') == 'autorizada' else '') ]
        for x in faltantes
    ] + [
        [ 'Divergência', x.get('data') or '—', x['nnf'], (x[campo_nome_chave] or '')[:40],
          x['chave'], _brl(x['vnf']), _brl(x['vl_sped']), _brl(x['dif']) ]
        for x in divergencias
    ]
    if not linhas:
        return f'<div class="emptyok">✓ {vazio_msg}</div>'
    dados_json = json.dumps(linhas, ensure_ascii=False)
    return f'''<style>
    .pend-pag-wrap .sppag{{display:flex;align-items:center;gap:10px;justify-content:center;padding:12px;font-size:12.5px;color:var(--ink2)}}
    .pend-pag-wrap .sppag button{{background:#eef1f7;border:none;border-radius:7px;padding:6px 12px;font-size:12px;font-weight:700;color:var(--navy);cursor:pointer}}
    .pend-pag-wrap .sppag button:disabled{{opacity:.35;cursor:default}}
    </style>
    <div class="pend-pag-wrap">
      <table class="pend"><thead><tr><th>Situação</th><th>Data</th><th>{col_doc}</th><th>{col_nome}</th>
      <th>Chave de acesso (44 dígitos)</th><th>Valor XML</th><th>Valor SPED</th><th>Diferença</th></tr></thead>
      <tbody id="pendBody"></tbody></table>
      <div class="sppag"><button id="pendPrev" onclick="pendPagina(-1)">‹ Anterior</button>
      <span id="pendInfo"></span><button id="pendNext" onclick="pendPagina(1)">Próxima ›</button></div>
    </div>
    <script>
    (function(){{
      var DADOS = {dados_json};
      var PAG = 0, POR_PAG = 200;
      function render(){{
        var body = document.getElementById('pendBody');
        body.innerHTML = '';
        var inicio = PAG * POR_PAG;
        var frag = document.createDocumentFragment();
        DADOS.slice(inicio, inicio + POR_PAG).forEach(function(l){{
          var tr = document.createElement('tr');
          var tagCls = l[0] === 'Faltante' ? 'f' : 'd';
          var difStyle = l[0] === 'Faltante' ? 'color:var(--neg);font-weight:700' : 'color:var(--warn);font-weight:700';
          var difTxt = l[0] === 'Faltante' ? l[7] : ('R$ ' + l[7]);
          var valSpedTxt = l[6] === '—' ? '—' : ('R$ ' + l[6]);
          var celulas = [
            {{ html: true, val: '<span class="tag ' + tagCls + '">' + l[0] + '</span>' }},
            {{ val: l[1] }}, {{ val: l[2] }}, {{ val: l[3] }}, {{ cls: 'chave', val: l[4] }},
            {{ val: 'R$ ' + l[5] }}, {{ val: valSpedTxt }}, {{ style: difStyle, val: difTxt }},
          ];
          celulas.forEach(function(c){{
            var td = document.createElement('td');
            if (c.cls) td.className = c.cls;
            if (c.style) td.style.cssText = c.style;
            if (c.html) td.innerHTML = c.val; else td.textContent = c.val;
            tr.appendChild(td);
          }});
          frag.appendChild(tr);
        }});
        body.appendChild(frag);
        var totalPag = Math.max(1, Math.ceil(DADOS.length / POR_PAG));
        document.getElementById('pendInfo').textContent = 'Página ' + (PAG + 1) + ' de ' + totalPag + ' · ' + DADOS.length + ' registro(s)';
        document.getElementById('pendPrev').disabled = PAG === 0;
        document.getElementById('pendNext').disabled = PAG >= totalPag - 1;
      }}
      window.pendPagina = function(delta){{
        var totalPag = Math.max(1, Math.ceil(DADOS.length / POR_PAG));
        PAG = Math.max(0, Math.min(PAG + delta, totalPag - 1));
        render();
      }};
      render();
    }})();
    </script>'''


def _html_difal_ac(d):
    """Quadro informativo do DIFAL do Acre na Conferência de Entradas (empresa do AC)."""
    if not d:
        return ''
    def dt(x):
        x = re.sub(r'[^0-9]', '', x or '')
        return f'{x[:2]}/{x[2:4]}/{x[4:]}' if len(x) == 8 else (x or '')
    sit = {'faltando': '', 'divergente': '', 'ok': '', 'zero': 'sem DIFAL', 'st_nota': 'ST retido na nota', 'transferencia': 'transferência da mesma empresa'}
    linhas = []
    for n in d['notas']:
        its = ''.join(
            f'<tr><td>{_esc(i["cod"])}</td><td>{_esc(i["descr"])[:60]}</td><td>{_esc(i["cfop"])}</td>'
            f'<td>{"ativo" if i["tipo"] == "ativo" else "uso e consumo"}</td><td class="n">R$ {_brl(i["valor"])}</td>'
            f'<td class="n">{"ST" if i["st"] else _brl(i["aliq"]) + "%"}</td><td class="n">{"—" if i["st"] else "R$ " + _brl(i["base"])}</td>'
            f'<td class="n"><b>{"retido" if i["st"] else "R$ " + _brl(i["difal"])}</b></td><td>{_esc(i["fonte"])}</td></tr>' for i in n['itens'])
        nota = sit.get(n['status'], '')
        obs = ''.join(f'<div class="dac-obs">{_esc(o)}</div>' for o in n['obs'])
        linhas.append(
            f'<tr class="{"dac-zero" if n["difal"] <= 0 else ""}"><td>{_esc(dt(n["data"]))}</td><td><b>{_esc(n["num"])}</b></td>'
            f'<td>{_esc(n["fornecedor"])[:42]}</td><td>{_esc(n["uf"])}</td><td>{" e ".join("ativo" if t == "ativo" else "uso e consumo" for t in n["tipos"])}</td>'
            f'<td class="n">{("R$ " + _brl(n["valor"])) if n["itens"] else "—"}</td><td class="n"><b>{("R$ " + _brl(n["difal"])) if n["difal"] > 0 else _esc(nota or "—")}</b></td>'
            + (f'<td><span class="dac-bt" onclick="var r=this.closest(\'tr\').nextElementSibling;r.hidden=!r.hidden;this.classList.toggle(\'on\')">{len(n["itens"])} item(ns)</span></td></tr>'
               f'<tr class="dac-det" hidden><td colspan="8"><table class="dac-it"><tr><th>Código</th><th>Produto</th><th>CFOP</th><th>Tipo</th>'
               f'<th class="n">Valor + frete e IPI</th><th class="n">Alíq. inter.</th><th class="n">Base dupla</th><th class="n">DIFAL</th><th>Valor de</th></tr>{its}</table>{obs}</td></tr>'
               if n['itens'] else f'<td>{obs}</td></tr>'))
    corpo = ''.join(linhas) or '<tr><td colspan="8" class="dac-vazio">Nenhuma entrada de uso e consumo ou ativo vinda de outro estado neste SPED.</td></tr>'
    sem_xml = (f'<div class="dac-av">{d["sem_xml"]} nota(s) sem o XML na pasta importada: o valor saiu do SPED, com o frete da nota rateado pelos itens.</div>'
               if d.get('sem_xml') else '')
    return f"""<div class="conf sec dac" style="animation-delay:.4s">
  <style>.dac h3{{font-size:15px;color:var(--navy);display:flex;align-items:center;gap:8px;margin:0 0 4px}}
  .dac .tg{{font-size:10.5px;font-weight:800;letter-spacing:.05em;background:#eef1fb;color:#2f4090;border-radius:20px;padding:3px 9px}}
  .dac-sub{{font-size:12.5px;color:#5a6785;margin-bottom:12px;line-height:1.5}}
  .dac-k{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}}.dac-k div{{border:1px solid #e6e9f2;border-radius:12px;padding:10px 12px}}
  .dac-k small{{font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#6b7392}}.dac-k b{{display:block;font-size:20px;margin-top:2px;color:#1f2a5a}}
  .dac table{{width:100%;border-collapse:collapse;font-size:12.3px}}.dac th{{text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:.04em;color:#6b7392;padding:7px 6px;border-bottom:1.5px solid #e3e6f0}}
  .dac td{{padding:7px 6px;border-bottom:1px solid #f0f2f7;vertical-align:top}}.dac .n{{text-align:right;white-space:nowrap}}.dac-zero td{{color:#8a93ad}}
  .dac-bt{{cursor:pointer;color:#2f4090;font-weight:600;font-size:11.5px;white-space:nowrap}}.dac-bt:before{{content:'▸ '}}.dac-bt.on:before{{content:'▾ '}}.dac-det>td{{background:#fafbfe;padding:4px 10px 10px}}.dac-it td,.dac-it th{{border-bottom:1px solid #eceff6}}.dac-obs{{font-size:11.3px;color:#6b7392;margin-top:4px}}
  .dac-av{{font-size:12px;color:#8a5b00;background:#fff7e0;border:1px solid #f3d27a;border-radius:10px;padding:8px 12px;margin-bottom:10px}}
  .dac-dae{{margin-top:14px;background:linear-gradient(135deg,#f5f7fc,#fff);border:1px solid #dfe4f1;border-radius:14px;padding:14px 16px;font-size:12.6px;line-height:1.6;color:#2b3352}}
  .dac-dae b.t{{color:#1f2a5a;font-size:13.5px}}.dac-dae ol{{margin:6px 0 0 18px;padding:0}}.dac-lei{{font-size:11px;color:#6b7392;margin-top:8px}}.dac-vazio{{text-align:center;color:#6b7392;padding:14px}}</style>
  <h3><span class="dot" style="background:var(--orange);width:8px;height:18px;border-radius:3px;display:inline-block"></span>DIFAL do Acre · uso e consumo e ativo <span class="tg">INFORMATIVO</span></h3>
  <div class="dac-sub">Empresa do Acre (registro 0000). No AC o diferencial de alíquotas é calculado pela SEFAZ na entrada da mercadoria e cobrado por
  Notificação de Lançamento, pago em DAE. <b>Não é apurado na EFD</b>: não entra em C197, E110 nem E116. Os valores abaixo servem para conferir a notificação antes de pagar.</div>
  <div class="dac-k"><div><small>Notas com DIFAL</small><b>{d['qtd']}</b></div><div><small>DIFAL calculado</small><b>R$ {_brl(d['total'])}</b></div>
  <div><small>Uso e consumo</small><b>R$ {_brl(d['uso'])}</b></div><div><small>Ativo imobilizado</small><b>R$ {_brl(d['ativo'])}</b></div></div>
  {sem_xml}
  <table><tr><th>Entrada</th><th>NF-e</th><th>Fornecedor</th><th>UF</th><th>Tipo</th><th class="n">Valor</th><th class="n">DIFAL calculado</th><th>Itens</th></tr>{corpo}</table>
  <div class="dac-dae"><b class="t">Como pagar o DIFAL (DAE), se for preciso</b><ol>
  <li><b>Notificação:</b> a SEFAZ-AC lança o ICMS da entrada (inclusive o diferencial de alíquotas) e emite a Notificação de Lançamento, avisada pelo DEC (caixa postal eletrônica da SEFAZ-AC).</li>
  <li><b>Emitir o DAE:</b> no SEFAZ Online (sefazonline.ac.gov.br), com o acesso da empresa ou do escritório, consulte as notificações da inscrição estadual e emita o DAE da notificação.</li>
  <li><b>Conferir antes de pagar:</b> compare o valor notificado com o DIFAL calculado aqui. Se for diferente, veja na nota a alíquota interestadual, o frete e o IPI; se o erro for da notificação, peça a revisão à SEFAZ-AC.</li>
  <li><b>Prazo:</b> entradas até o dia 15 vencem no dia 15 do mês seguinte; entradas do dia 16 em diante vencem no penúltimo dia útil do mês seguinte.</li>
  <li><b>Nota sem notificação:</b> se o DIFAL é devido e a SEFAZ não notificou, emita um DAE avulso no SEFAZ Online (Emissão de DAE Avulso), com o código de receita do diferencial de alíquotas (1641 uso e consumo, 1642 ativo imobilizado), o mês de referência e o valor calculado. Vencido, paga com acréscimos.</li></ol>
  <div class="dac-lei">Base dupla, com o imposto por dentro: LC 55/1997 (AC), art. 6º, XI e § 8º, e art. 8º (LC 417/2022); RICMS-AC, art. 5º, IX-A, §§ 8º e 9º, e art. 7º (Decreto 11.206/2023).
  Alíquota interna de 19% (LC 422/2022). Frete na base, fornecedor do Simples e transferência: RICMS-AC, art. 97, §§ 3º, 5º e 7º-B. Prazo: RICMS-AC, art. 93, VI.
  Lançamento na EFD só para estabelecimento com regime especial (Manual da EFD do AC, IN DIAT 2/2018, itens 8 e 9).</div></div>
</div>"""


def gerar_conferencia_html(cf, compras_cfop=None, cliente=False):
    emp = cf['empresa']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    status_segs = [('Conciliadas', cf['qtd_conciliadas'], '#0ea472'),
                   ('Divergências', cf['qtd_divergencias'], '#d4711a'),
                   ('Faltantes', cf['qtd_faltantes'], '#e23d4c')]
    arcs_status = _donut(status_segs, is_money=False)
    tot_s = cf['importadas'] or 1
    leg_status = ''.join(
        f'<div class="lg"><span class="dot" style="background:{c}"></span>{l}<b>{v}</b><span class="pc">{v/tot_s*100:.1f}%</span></div>'
        for l, v, c in status_segs)

    # rosca de entradas por CFOP (colorida)
    palette = ['#1f2a5a', '#e8632b', '#2aa9a0', '#3a7bd5', '#e0a92e', '#9aa3c0', '#7c3aed', '#0ea472']
    cc = (compras_cfop or cf.get('compras_cfop') or [])[:8]
    cfop_segs = [(r['cfop'], r['valor'], palette[i % len(palette)]) for i, r in enumerate(cc)]
    arcs_cfop = _donut(cfop_segs) if cfop_segs else ''
    tot_c = sum(v for _, v, _ in cfop_segs) or 1
    leg_cfop = ''.join(
        f'<div class="lg"><span class="dot" style="background:{c}"></span>{cod} · {_esc(_cfop_desc(cod))}<b>R$ {_brl(v)}</b><span class="pc">{v/tot_c*100:.0f}%</span></div>'
        for cod, v, c in cfop_segs)

    dif = round(cf['total_xml'] - cf['total_sped_correspondente'], 2)
    pend_table = _tabela_pendencias_paginada(
        cf['faltantes'], cf['divergencias'], 'fornecedor',
        'Todas as notas de entrada importadas estão no SPED com valores conferindo.',
        'NF-e', 'Fornecedor')

    # ---- direção inversa: nota ESCRITURADA no SPED sem o XML correspondente ----
    sped_sx_rows = ''.join(
        f'<tr><td>{_esc(r["data"])}</td><td>{_esc(r["nnf"])}</td><td>{_esc(r["fornecedor"])[:40]}</td>'
        f'<td class="chave">{_esc(r["chave"])}</td><td>R$ {_brl(r["vl"])}</td></tr>'
        for r in cf.get('sped_sem_xml', []))
    if not sped_sx_rows:
        sped_sx_table = '<div class="emptyok">✓ Toda nota de entrada escriturada no SPED tem o XML correspondente na pasta importada.</div>'
    else:
        sped_sx_table = ('<table class="pend"><thead><tr><th>Data</th><th>NF-e</th><th>Fornecedor</th>'
                         '<th>Chave de acesso (44 dígitos)</th><th>Valor no SPED</th></tr></thead>'
                         f'<tbody>{sped_sx_rows}</tbody></table>')

    # aviso do que foi descartado (eventos e saídas)
    descarte = []
    if cf.get('ignorados_evento'):
        descarte.append(f'{cf["ignorados_evento"]} arquivo(s) de evento/cancelamento (não são nota)')
    if cf.get('qtd_saidas'):
        descarte.append(f'{cf["qtd_saidas"]} nota(s) de saída (NFC-e/próprias) — não entram na conferência de entradas')
    descarte_html = ('<div class="descarte">Ignorados nesta conferência: ' + ' · '.join(descarte) + '.</div>') if descarte else ''

    # faltantes canceladas/denegadas na SEFAZ: não vão para o SPED (separadas das faltantes)
    canc = cf.get('faltantes_canceladas') or []
    n_aut, n_sem = int(cf.get('qtd_falt_autorizadas') or 0), int(cf.get('qtd_falt_sem_consulta') or 0)
    canc_html = ''
    if canc:
        linhas_c = ''.join(
            f'<tr><td><span class="tag c">{"Denegada" if x.get("sit") == "denegada" else "Cancelada"}</span></td><td>{_esc(x.get("data") or "—")}</td>'
            f'<td>{_esc(x.get("nnf"))}</td><td>{_esc((x.get("fornecedor") or "")[:40])}</td><td class="chave">{_esc(x.get("chave"))}</td>'
            f'<td>R$ {_brl(x.get("vnf") or 0)}</td><td>{_esc(x.get("sit_fonte") or "")}{(" · " + _esc(x["sit_quando"][8:10] + "/" + x["sit_quando"][5:7] + "/" + x["sit_quando"][:4])) if len(x.get("sit_quando") or "") >= 10 else ""}</td></tr>'
            for x in sorted(canc, key=lambda x: (x.get('data') or '', x.get('nnf') or '')))
        canc_html = (f'<div class="card sec canc-card" style="animation-delay:.12s"><h3><span class="dot" style="background:#64748b"></span>'
                     f'Faltantes canceladas na SEFAZ · {len(canc)} nota(s) · R$ {_brl(sum(float(x.get("vnf") or 0) for x in canc))}</h3>'
                     '<div class="descarte" style="margin:4px 0 10px">Estas notas não estão no SPED e estão canceladas (ou denegadas) na SEFAZ: '
                     'não se escrituram — nota cancelada não tem validade e não dá direito a crédito. Por isso saíram das faltantes.</div>'
                     '<table class="pend"><thead><tr><th>Situação</th><th>Data</th><th>NF-e</th><th>Fornecedor</th><th>Chave de acesso (44 dígitos)</th>'
                     f'<th>Valor XML</th><th>Fonte</th></tr></thead><tbody>{linhas_c}</tbody></table></div>')
    if (canc or n_aut or n_sem) and not cliente:
        partes = [f'{n_aut} autorizada(s) na SEFAZ'] if n_aut else []
        if canc:
            partes.append(f'{len(canc)} cancelada(s)/denegada(s) (separadas abaixo)')
        if n_sem:
            partes.append(f'{n_sem} sem consulta na SEFAZ')
        canc_html = (f'<div class="descarte">Situação das notas que não estão no SPED: {" · ".join(partes)}.</div>') + canc_html

    # ALERTA: XMLs de entrada cujo destinatário não é a empresa do SPED importado (pasta errada/mesclada)
    alerta_outra_html = ''
    if cf.get('qtd_outra_empresa'):
        grupos = cf.get('outra_empresa_grupos', [])
        itens = ''.join(
            f'<li><b>{_esc(g["nome"] or "(sem nome)")}</b> — CNPJ {_esc(_fmt_cnpj(g["cnpj"]))} · {g["qtd"]} arquivo(s)</li>'
            for g in grupos)
        alerta_outra_html = f"""<div class="alerta-oe">
          <div class="alerta-oe-t">⚠ {cf['qtd_outra_empresa']} arquivo(s) XML pertencem a OUTRA EMPRESA — não foram incluídos na conferência</div>
          <div class="alerta-oe-s">O destinatário dessas notas não é <b>{_esc(emp.get('empresa',''))}</b> (CNPJ {_esc(_fmt_cnpj(re.sub(r'[^0-9]','',emp.get('cnpj','') or '')))}).
          Provavelmente vieram misturados na pasta de XMLs. Confira a origem antes de prosseguir:</div>
          <ul class="alerta-oe-l">{itens}</ul>
        </div>"""

    w_sped = (cf['total_sped_correspondente'] / cf['total_xml'] * 100) if cf['total_xml'] else 0
    dif_box = (f'<div class="vr-ok"><span>Valores conferem</span><span>R$ {_brl(dif)}</span></div>'
               if abs(dif) < 0.02 else
               f'<div class="vr-dif"><span>Diferença a resolver (notas pendentes)</span><span>R$ {_brl(dif)}</span></div>')

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Conferência NF-e × SPED · {_esc(emp.get('empresa',''))}</title>
<style>{_CSS}</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>{'Liddera | Inteligência em Negócios' if cliente else 'FiscoCont+ · Módulo Fiscal'}</b><div>{'Conferência de Notas Fiscais de Entrada' if cliente else 'Conferência NF-e Entradas × SPED Fiscal'}</div></div>
    {'' if cliente else '<span class="tagint">uso interno do escritório</span>'}</header>
  {alerta_outra_html}
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(emp.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(emp.get('cnpj',''))} · {_esc(emp.get('periodo',''))}</div>
  </div><div class="imp"><span class="ibtn on">✓ SPED importado</span><span class="ibtn">✓ {cf['importadas']} XMLs</span></div></div>
  <div class="cstats sec" style="animation-delay:.1s">
    <div class="cstat t"><div class="v cnt" data-t="{cf['importadas']}" data-int="1">0</div><div class="l">NF-e importadas</div></div>
    <div class="cstat ok"><div class="v cnt" data-t="{cf['qtd_conciliadas']}" data-int="1">0</div><div class="l">Conciliadas (valor bate)</div></div>
    <div class="cstat f"><div class="v cnt" data-t="{cf['qtd_faltantes']}" data-int="1">0</div><div class="l">Faltantes no SPED</div></div>
    <div class="cstat d"><div class="v cnt" data-t="{cf['qtd_divergencias']}" data-int="1">0</div><div class="l">Divergência de valor</div></div>
    {f'<div class="cstat t"><div class="v cnt" data-t="{len(canc)}" data-int="1">0</div><div class="l">Faltantes canceladas na SEFAZ</div></div>' if canc else ''}
    {'' if cliente else f'<div class="cstat f"><div class="v cnt" data-t="{cf.get("qtd_sped_sem_xml",0)}" data-int="1">0</div><div class="l">No SPED sem XML</div></div>'}
  </div>
  {descarte_html}
  {canc_html}
  <div class="grid2">
    <div class="card sec" style="animation-delay:.15s"><h3><span class="dot"></span>Status da conferência</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_status}</svg>
        <div class="center"><div class="big">{_brl(cf['pct_conciliado'])}%</div><div class="sm">conciliado</div></div></div>
        <div class="legend">{leg_status}</div></div>
    </div>
    <div class="card sec" style="animation-delay:.2s"><h3><span class="dot"></span>Entradas por CFOP</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_cfop}</svg>
        <div class="center"><div class="big">{cf['importadas']}</div><div class="sm">importadas</div></div></div>
        <div class="legend">{leg_cfop or '<div style=color:#6b7392;font-size:12.5px>Importe o SPED para ver por CFOP.</div>'}</div></div>
    </div>
  </div>
  <div class="grid2">
    <div class="card sec" style="animation-delay:.25s"><h3><span class="dot"></span>Conciliação de valores</h3>
      <div class="valrec">
        <div class="vr"><div class="top"><span>Total dos XMLs importados</span><b>R$ {_brl(cf['total_xml'])}</b></div><div class="bar"><span style="--w:100%;background:var(--navy)"></span></div></div>
        <div class="vr"><div class="top"><span>Correspondente no SPED</span><b>R$ {_brl(cf['total_sped_correspondente'])}</b></div><div class="bar"><span style="--w:{w_sped:.1f}%;background:var(--pos)"></span></div></div>
        {dif_box}
      </div>
    </div>
    <div class="conf sec" style="animation-delay:.3s"><h3 style="font-size:15px;color:var(--navy);display:flex;align-items:center;gap:8px;margin-bottom:6px"><span class="dot" style="background:var(--orange);width:8px;height:18px;border-radius:3px;display:inline-block"></span>Pendências</h3>{pend_table}</div>
  </div>
  {'' if cliente else f'<div class="conf sec" style="animation-delay:.35s"><h3 style="font-size:15px;color:var(--navy);display:flex;align-items:center;gap:8px;margin-bottom:6px"><span class="dot" style="background:var(--orange);width:8px;height:18px;border-radius:3px;display:inline-block"></span>Escriturado no SPED sem o XML correspondente</h3>{sped_sx_table}</div>'}
  {'' if cliente else _html_difal_ac(cf.get('difal_ac'))}
  <footer>{'Liddera | Inteligência em Negócios Ltda' if cliente else 'FiscoCont+ · Conferência interna · Liddera | Inteligência em Negócios Ltda'}</footer>
</div>{_COUNT_JS}</body></html>"""

# --------------------------------------------------------------------------- #
# Conferência NF-e/NFC-e de SAÍDA × SPED (espelho da de entradas)
# --------------------------------------------------------------------------- #
def conferencia_saidas(sped, xml_paths, tol=0.02):
    idx = sped.get('saidas_index', {})
    empresa_cnpj = re.sub(r'\D', '', (sped.get('empresa', {}).get('cnpj') or ''))
    faltantes, divergencias, conciliadas = [], [], []
    total_xml = 0.0
    total_sped = 0.0
    ignorados_evento = 0     # xml que não é nota (evento/cancelamento/inutilização)
    nao_pertence = []        # notas cujo EMITENTE não é a empresa do SPED (entrada, ou saída de outra empresa)
    for p in xml_paths:
        x = parse_xml(p)
        if not x['is_nota']:
            ignorados_evento += 1
            continue
        # 2.4.57: só as SAÍDAS de fato — emitidas pela própria empresa do SPED e com tpNF = 1. Entradas (compras de
        # fornecedores ou notas de entrada emitidas pela própria empresa) misturadas no lote são ignoradas em silêncio
        if not (empresa_cnpj and x['cnpj'] == empresa_cnpj) or x.get('tp') == '0':
            nao_pertence.append(x)
            continue
        total_xml += x['vnf']
        sp = idx.get(x['chave'])
        if not sp:
            faltantes.append({**x, 'caminho': p})
        else:
            total_sped += sp['vl']
            dif = round(x['vnf'] - sp['vl'], 2)
            if abs(dif) > tol:
                divergencias.append({**x, 'vl_sped': sp['vl'], 'dif': dif})
            else:
                conciliadas.append({**x, 'vl_sped': sp['vl']})
    importadas = len(conciliadas) + len(divergencias) + len(faltantes)
    nao_pertence_grp = {}
    for x in nao_pertence:
        k = x['cnpj'] or '(sem CNPJ)'
        g = nao_pertence_grp.setdefault(k, {'cnpj': k, 'nome': x['fornecedor'], 'qtd': 0})
        g['qtd'] += 1
    return {
        'empresa': sped.get('empresa', {}),
        'importadas': importadas,
        'qtd_conciliadas': len(conciliadas),
        'qtd_faltantes': len(faltantes),
        'qtd_divergencias': len(divergencias),
        'encontradas': len(conciliadas) + len(divergencias),
        'total_xml': round(total_xml, 2),
        'total_sped_correspondente': round(total_sped, 2),
        'faltantes': faltantes,
        'divergencias': divergencias,
        'ignorados_evento': ignorados_evento,
        'qtd_nao_pertence': len(nao_pertence),
        'nao_pertence_grupos': sorted(nao_pertence_grp.values(), key=lambda g: -g['qtd']),
        'pct_conciliado': round((len(conciliadas) / importadas * 100) if importadas else 0.0, 1),
        'vendas_cfop': sped.get('vendas_cfop', []),
    }


def gerar_conferencia_saidas_html(cf, vendas_cfop=None, cliente=False):
    emp = cf['empresa']
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    status_segs = [('Conciliadas', cf['qtd_conciliadas'], '#0ea472'),
                   ('Divergências', cf['qtd_divergencias'], '#d4711a'),
                   ('Faltantes', cf['qtd_faltantes'], '#e23d4c')]
    arcs_status = _donut(status_segs, is_money=False)
    tot_s = cf['importadas'] or 1
    leg_status = ''.join(
        f'<div class="lg"><span class="dot" style="background:{c}"></span>{l}<b>{v}</b><span class="pc">{v/tot_s*100:.1f}%</span></div>'
        for l, v, c in status_segs)

    palette = ['#e8632b', '#1f2a5a', '#2aa9a0', '#3a7bd5', '#e0a92e', '#9aa3c0', '#7c3aed', '#0ea472']
    vc = (vendas_cfop or cf.get('vendas_cfop') or [])[:8]
    cfop_segs = [(r['cfop'], r['valor'], palette[i % len(palette)]) for i, r in enumerate(vc)]
    arcs_cfop = _donut(cfop_segs) if cfop_segs else ''
    tot_c = sum(v for _, v, _ in cfop_segs) or 1
    leg_cfop = ''.join(
        f'<div class="lg"><span class="dot" style="background:{c}"></span>{cod} · {_esc(_cfop_desc(cod))}<b>R$ {_brl(v)}</b><span class="pc">{v/tot_c*100:.0f}%</span></div>'
        for cod, v, c in cfop_segs)

    dif = round(cf['total_xml'] - cf['total_sped_correspondente'], 2)
    pend_table = _tabela_pendencias_paginada(
        cf['faltantes'], cf['divergencias'], 'destinatario',
        'Todas as notas de saída importadas estão no SPED com valores conferindo.',
        'NF-e/NFC-e', 'Destinatário')

    descarte = []
    if cf.get('ignorados_evento'):
        descarte.append(f'{cf["ignorados_evento"]} arquivo(s) de evento/cancelamento (não são nota)')
    descarte_html = ('<div class="descarte">Ignorados nesta conferência: ' + ' · '.join(descarte) + '.</div>') if descarte else ''

    # ALERTA: XMLs cujo emitente não é a empresa do SPED (entrada misturada, ou saída de outra empresa)
    alerta_np_html = ''
    if False and cf.get('qtd_nao_pertence'):     # 2.4.57: o aviso confundia a equipe — as entradas só ficam de fora
        grupos = cf.get('nao_pertence_grupos', [])
        itens = ''.join(
            f'<li><b>{_esc(g["nome"] or "(sem nome)")}</b> — CNPJ {_esc(_fmt_cnpj(g["cnpj"]))} · {g["qtd"]} arquivo(s)</li>'
            for g in grupos)
        alerta_np_html = f"""<div class="alerta-oe">
          <div class="alerta-oe-t">⚠ {cf['qtd_nao_pertence']} arquivo(s) XML NÃO foram emitidos por esta empresa — não foram incluídos na conferência</div>
          <div class="alerta-oe-s">O emitente dessas notas não é <b>{_esc(emp.get('empresa',''))}</b> (CNPJ {_esc(_fmt_cnpj(re.sub(r'[^0-9]','',emp.get('cnpj','') or '')))}).
          Podem ser notas de ENTRADA (compra) misturadas na pasta, ou saídas de outra empresa. Confira antes de prosseguir:</div>
          <ul class="alerta-oe-l">{itens}</ul>
        </div>"""

    w_sped = (cf['total_sped_correspondente'] / cf['total_xml'] * 100) if cf['total_xml'] else 0
    dif_box = (f'<div class="vr-ok"><span>Valores conferem</span><span>R$ {_brl(dif)}</span></div>'
               if abs(dif) < 0.02 else
               f'<div class="vr-dif"><span>Diferença a resolver (notas pendentes)</span><span>R$ {_brl(dif)}</span></div>')

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Conferência de Saídas × SPED · {_esc(emp.get('empresa',''))}</title>
<style>{_CSS}</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>{'Liddera | Inteligência em Negócios' if cliente else 'FiscoCont+ · Módulo Fiscal'}</b><div>{'Conferência de Notas Fiscais de Saída' if cliente else 'Conferência NF-e/NFC-e de Saída × SPED Fiscal'}</div></div>
    {'' if cliente else '<span class="tagint">uso interno do escritório</span>'}</header>
  {alerta_np_html}
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(emp.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(emp.get('cnpj',''))} · {_esc(emp.get('periodo',''))}</div>
  </div><div class="imp"><span class="ibtn on">✓ SPED importado</span><span class="ibtn">✓ {cf['importadas']} XMLs</span></div></div>
  <div class="cstats sec" style="animation-delay:.1s">
    <div class="cstat t"><div class="v cnt" data-t="{cf['importadas']}" data-int="1">0</div><div class="l">Notas de saída importadas</div></div>
    <div class="cstat ok"><div class="v cnt" data-t="{cf['qtd_conciliadas']}" data-int="1">0</div><div class="l">Conciliadas (valor bate)</div></div>
    <div class="cstat f"><div class="v cnt" data-t="{cf['qtd_faltantes']}" data-int="1">0</div><div class="l">Faltantes no SPED</div></div>
    <div class="cstat d"><div class="v cnt" data-t="{cf['qtd_divergencias']}" data-int="1">0</div><div class="l">Divergência de valor</div></div>
  </div>
  {descarte_html}
  <div class="grid2">
    <div class="card sec" style="animation-delay:.15s"><h3><span class="dot"></span>Status da conferência</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_status}</svg>
        <div class="center"><div class="big">{_brl(cf['pct_conciliado'])}%</div><div class="sm">conciliado</div></div></div>
        <div class="legend">{leg_status}</div></div>
    </div>
    <div class="card sec" style="animation-delay:.2s"><h3><span class="dot"></span>Saídas por CFOP</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{arcs_cfop}</svg>
        <div class="center"><div class="big">{cf['importadas']}</div><div class="sm">importadas</div></div></div>
        <div class="legend">{leg_cfop or '<div style=color:#6b7392;font-size:12.5px>Importe o SPED para ver por CFOP.</div>'}</div></div>
    </div>
  </div>
  <div class="grid2">
    <div class="card sec" style="animation-delay:.25s"><h3><span class="dot"></span>Conciliação de valores</h3>
      <div class="valrec">
        <div class="vr"><div class="top"><span>Total dos XMLs importados</span><b>R$ {_brl(cf['total_xml'])}</b></div><div class="bar"><span style="--w:100%;background:var(--navy)"></span></div></div>
        <div class="vr"><div class="top"><span>Correspondente no SPED</span><b>R$ {_brl(cf['total_sped_correspondente'])}</b></div><div class="bar"><span style="--w:{w_sped:.1f}%;background:var(--pos)"></span></div></div>
        {dif_box}
      </div>
    </div>
    <div class="conf sec" style="animation-delay:.3s"><h3 style="font-size:15px;color:var(--navy);display:flex;align-items:center;gap:8px;margin-bottom:6px"><span class="dot" style="background:var(--orange);width:8px;height:18px;border-radius:3px;display:inline-block"></span>Pendências</h3>{pend_table}</div>
  </div>
  <footer>{'Liddera | Inteligência em Negócios Ltda' if cliente else 'FiscoCont+ · Conferência interna · Liddera | Inteligência em Negócios Ltda'}</footer>
</div>{_COUNT_JS}</body></html>"""

# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def gerar_documentos_html(sped: dict) -> str:
    emp = sped.get('empresa', {})
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    docs = sped.get('documentos_entrada', [])
    resumo = sped.get('resumo_tipo_doc', [])
    compras = sped.get('compras_cfop', [])
    saidas = sped.get('saidas_cfop', [])
    tot_val = sped.get('total_doc_valor', 0.0)
    tot_icms = sped.get('total_doc_icms', 0.0)

    cor_tipo = {'NF-e': '#1f2a5a', 'CT-e': '#e8632b', 'NF3-e': '#14b8a6', 'NFCom': '#e0a92e', 'Energia/Com.': '#a855f7'}
    _PAL = ['#1f2a5a', '#e8632b', '#14b8a6', '#4f46e5', '#f59e0b', '#0ea5e9', '#a855f7', '#94a3b8']

    # KPIs por tipo
    chips = ''.join(
        f'<div class="cstat"><div class="v">{t["qtd"]}</div><div class="l">{_esc(t["tipo"])}</div></div>'
        for t in resumo)

    # Pizza por tipo (usa _donut com raio grande = pizza cheia)
    segs_tipo = [(t['tipo'], t['valor'], cor_tipo.get(t['tipo'], '#94a3b8')) for t in resumo]
    pie = _donut(segs_tipo, cx=90, cy=90, r=45, sw=90)
    leg_tipo = ''.join(
        f'<div class="lg"><span class="dot" style="background:{cor_tipo.get(t["tipo"],"#94a3b8")}"></span>{_esc(t["tipo"])}'
        f'<b>R$ {_brl(t["valor"])}</b></div>' for t in resumo)

    # Donut por CFOP (entradas)
    top_cfop = compras[:8]
    segs_cfop = [(c['cfop'], c['valor'], _PAL[i % len(_PAL)]) for i, c in enumerate(top_cfop)]
    donut_cfop = _donut(segs_cfop, cx=90, cy=90, r=66, sw=26)
    leg_cfop = ''.join(
        f'<div class="lg"><span class="dot" style="background:{_PAL[i%len(_PAL)]}"></span>{_esc(c["cfop"])} · {_esc(c["desc"])[:26]}'
        f'<b>R$ {_brl(c["valor"])}</b></div>' for i, c in enumerate(top_cfop))
    maxc = max((c['valor'] for c in compras), default=1)
    maxs = max((c['valor'] for c in saidas), default=1)

    # Tabela agrupada por tipo
    body = ''
    for t in resumo:
        tp = t['tipo']
        body += (f'<tr class="grp"><td colspan="5"><span class="gd" style="background:{cor_tipo.get(tp,"#94a3b8")}"></span>'
                 f'{_esc(tp)} · {t["qtd"]} documento(s) · R$ {_brl(t["valor"])}'
                 f'{" · ICMS R$ " + _brl(t["icms"]) if t["icms"] else ""}</td></tr>')
        for d in docs:
            if d['tipo'] != tp:
                continue
            icms = f'R$ {_brl(d["icms"])}' if d['icms'] else '<span class="muted">—</span>'
            body += (f'<tr><td>{_esc(d["data"])}</td><td>{_esc(d["num"])}</td>'
                     f'<td class="chave">{_esc(d["chave"])}</td><td class="num">R$ {_brl(d["valor"])}</td>'
                     f'<td class="num">{icms}</td></tr>')

    saidas_bars = _bars(saidas[:8], 'var(--orange)', maxs) if saidas else '<div class="muted" style="padding:14px">Sem saídas por CFOP no período.</div>'

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Documentos de entrada · {_esc(emp.get('empresa',''))}</title>
<style>{_CSS}
.docwrap table{{width:100%;border-collapse:collapse;font-size:12.5px}}
.docwrap thead th{{text-align:left;color:var(--ink2);font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:9px 10px;border-bottom:1px solid var(--line);position:sticky;top:0;background:#fff}}
.docwrap thead th.num,.docwrap td.num{{text-align:right}}
.docwrap td{{padding:8px 10px;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}}
.docwrap td.chave{{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:10px;color:#475069;word-break:break-all;max-width:230px}}
.docwrap tr.grp td{{background:#f3f5fb;font-weight:800;color:var(--navy);font-size:11.5px;letter-spacing:.3px;padding:9px 12px}}
.docwrap tr.grp .gd{{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:8px;vertical-align:middle}}
.muted{{color:var(--ink2)}}
.pie-wrap{{display:flex;align-items:center;gap:16px}}.pie-wrap .legend{{flex:1}}
</style></head><body><div class="wrap">
  <div class="toolbar no-print" style="display:flex;gap:10px;margin-bottom:14px;align-items:center">
    <span style="color:var(--orange);font-weight:800">LIDDERA · Documentos de entrada</span>
    <button onclick="window.print()" style="margin-left:auto;background:var(--orange);color:#fff;border:0;border-radius:9px;padding:9px 14px;font-size:13px;cursor:pointer">⬇ Exportar PDF</button>
  </div>
  <header class="sec">{logo_html}
    <div class="h-txt"><b>FiscoCont+ · Módulo Fiscal</b><div>Relação de documentos de entrada (NF-e · CT-e · NF3-e · NFCom)</div></div>
    <span class="tagint">a partir do SPED Fiscal</span></header>
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(emp.get('empresa',''))}</h1>
    <div class="meta">CNPJ {_esc(emp.get('cnpj',''))} · {_esc(emp.get('periodo',''))}</div>
  </div><div class="imp"><span class="ibtn on">✓ {len(docs)} documentos</span><span class="ibtn">R$ {_brl(tot_val)}</span></div></div>

  <div class="cstats sec" style="animation-delay:.1s">
    <div class="cstat t"><div class="v">{len(docs)}</div><div class="l">Documentos de entrada</div></div>
    <div class="cstat ok"><div class="v" style="font-size:20px">R$ {_brl(tot_val)}</div><div class="l">Valor total</div></div>
    <div class="cstat d"><div class="v" style="font-size:20px">R$ {_brl(tot_icms)}</div><div class="l">ICMS destacado</div></div>
    {chips}
  </div>

  <div class="grid2 sec" style="animation-delay:.15s">
    <div class="card"><h3><span class="dot"></span>Documentos por tipo (pizza)</h3>
      <div class="pie-wrap"><svg width="180" height="180" viewBox="0 0 180 180">{pie}</svg>
      <div class="legend">{leg_tipo}</div></div></div>
    <div class="card"><h3><span class="dot"></span>Entradas por CFOP</h3>
      <div class="donut-row"><div class="donut"><svg width="180" height="180" viewBox="0 0 180 180">
        <circle cx="90" cy="90" r="66" fill="none" stroke="#eef1f7" stroke-width="26"/>{donut_cfop}</svg></div>
        <div class="legend">{leg_cfop}</div></div></div>
  </div>

  <div class="card sec docwrap" style="animation-delay:.2s"><h3><span class="dot"></span>Relação de documentos</h3>
    <table><thead><tr><th>Data</th><th>Nº</th><th>Chave de acesso (44 dígitos)</th><th class="num">Valor</th><th class="num">ICMS</th></tr></thead>
    <tbody>{body}</tbody></table></div>

  <div class="card sec" style="animation-delay:.25s"><h3><span class="dot"></span>Saídas por CFOP</h3>{saidas_bars}</div>

  <footer style="text-align:center;color:var(--ink2);font-size:11px;margin-top:16px">Gerado pelo FiscoCont+ · Liddera | Inteligência em Negócios Ltda · fonte: SPED Fiscal</footer>
</div>{_COUNT_JS}</body></html>"""


# --------------------------------------------------------------------------- #
# Painel do Simples Nacional — parser do Extrato do PGDAS-D
# --------------------------------------------------------------------------- #
# Tabelas oficiais dos Anexos I a V (LC 123/2006, valores vigentes desde jan/2018,
# sem alteração até 2027 por força da Reforma Tributária/LC 214-2025). Cada faixa:
# (limite superior do RBT12, alíquota nominal, parcela a deduzir).
_ANEXOS_SN = {
    'I': [  # Comércio
        (180000.00, 0.0400, 0.00),
        (360000.00, 0.0730, 5940.00),
        (720000.00, 0.0950, 13860.00),
        (1800000.00, 0.1070, 22500.00),
        (3600000.00, 0.1430, 87300.00),
        (4800000.00, 0.1900, 378000.00),
    ],
    'II': [  # Indústria
        (180000.00, 0.0450, 0.00),
        (360000.00, 0.0780, 5940.00),
        (720000.00, 0.1000, 13860.00),
        (1800000.00, 0.1120, 22500.00),
        (3600000.00, 0.1470, 85500.00),
        (4800000.00, 0.3000, 720000.00),
    ],
    'III': [  # Serviços (regra geral)
        (180000.00, 0.0600, 0.00),
        (360000.00, 0.1120, 9360.00),
        (720000.00, 0.1350, 17640.00),
        (1800000.00, 0.1600, 35640.00),
        (3600000.00, 0.2100, 125640.00),
        (4800000.00, 0.3300, 648000.00),
    ],
    'IV': [  # Serviços (construção, vigilância, limpeza, advocacia etc. — sem CPP no DAS)
        (180000.00, 0.0450, 0.00),
        (360000.00, 0.0900, 8100.00),
        (720000.00, 0.1020, 12420.00),
        (1800000.00, 0.1400, 39780.00),
        (3600000.00, 0.2200, 183780.00),
        (4800000.00, 0.3300, 828000.00),
    ],
    'V': [  # Serviços intelectuais (sujeitos ao Fator r)
        (180000.00, 0.1550, 0.00),
        (360000.00, 0.1800, 4500.00),
        (720000.00, 0.1950, 9900.00),
        (1800000.00, 0.2050, 17100.00),
        (3600000.00, 0.2300, 62100.00),
        (4800000.00, 0.3050, 540000.00),
    ],
}

def _detectar_anexo(descricao):
    """Identifica o Anexo a partir da descrição da atividade no PGDAS-D.
    Serviços (Anexos III/IV/V) sempre vêm com "Sujeitos ao Anexo X" explícito
    na descrição — mas Comércio (Anexo I) e Indústria (Anexo II) costumam vir
    SEM mencionar o Anexo, só pelo tipo da atividade ("Revenda de mercadorias",
    "Venda de mercadorias industrializadas") — achado real testando um extrato
    de comércio de verdade, onde a detecção por regex simples falhava."""
    m = re.search(r'Anexo\s+([IVX]+)', descricao)
    if m:
        return m.group(1)
    d = descricao.lower()
    if 'revenda de mercadoria' in d:
        return 'I'
    if 'venda de mercadoria' in d and 'industrializad' in d:
        return 'II'
    return None

def calcular_aliquota_efetiva(rbt12, anexo):
    """Fórmula oficial: aliq. efetiva = (RBT12 × aliq. nominal − parcela a deduzir) / RBT12.
    Retorna None se o Anexo não for reconhecido (ex.: MEI, ou string composta tipo "I e III"
    — nesses casos o cálculo depende de regra própria não coberta aqui)."""
    tabela = _ANEXOS_SN.get((anexo or '').strip().upper())
    if not tabela or rbt12 is None or rbt12 <= 0:
        return None
    faixa_n = None
    aliq_nominal = parcela_deduzir = 0.0
    limite_inf = 0.0
    for i, (limite_sup, aliq, parcela) in enumerate(tabela, start=1):
        if rbt12 <= limite_sup:
            faixa_n, aliq_nominal, parcela_deduzir = i, aliq, parcela
            break
        limite_inf = limite_sup
    if faixa_n is None:
        # acima do teto de R$4,8mi — fora do Simples, mantém a última faixa como referência
        faixa_n, aliq_nominal, parcela_deduzir = len(tabela), tabela[-1][1], tabela[-1][2]
    aliq_efetiva = ((rbt12 * aliq_nominal) - parcela_deduzir) / rbt12
    return {
        'anexo': anexo, 'faixa': faixa_n, 'aliquota_nominal': round(aliq_nominal * 100, 2),
        'parcela_deduzir': round(parcela_deduzir, 2), 'aliquota_efetiva': round(aliq_efetiva * 100, 4),
        'limite_inferior_faixa': limite_inf,
    }

_MONEY_RE = r'[\d.]+,\d{2}'
# Nomes de tributo reconhecidos na tabela do PGDAS-D — inclui CBS/IBS, que passam a
# aparecer nos extratos a partir de jan/2027 (Reforma Tributária, Resolução CGSN
# 190/2026): CBS substitui PIS+COFINS na partilha, IBS aparece como coluna nova.
# ATENÇÃO: até a data desta implementação (set/2026) a Receita ainda não publicou
# nenhum extrato real nesse formato novo — isso é preparação bem pesquisada, mas
# não testada contra um exemplo de verdade. Vale conferir assim que o 1º extrato
# de 2027 chegar.
_TRIB_NOMES_TODOS = ['IRPJ', 'CSLL', 'COFINS', 'PIS/Pasep', 'CBS', 'INSS/CPP', 'ICMS', 'IBS', 'IPI', 'ISS']
_TRIB_CHAVE = {'IRPJ': 'irpj', 'CSLL': 'csll', 'COFINS': 'cofins', 'PIS/Pasep': 'pis_pasep', 'CBS': 'cbs',
               'INSS/CPP': 'inss_cpp', 'ICMS': 'icms', 'IBS': 'ibs', 'IPI': 'ipi', 'ISS': 'iss'}
_TRIB_NOME_ALT = '|'.join(re.escape(n) for n in _TRIB_NOMES_TODOS)
_TRIB_HDR_RE = r'((?:(?:' + _TRIB_NOME_ALT + r')\s+)+)Total'
_TRIB_KEYS = list(_TRIB_CHAVE.values()) + ['total']  # todas as chaves POSSÍVEIS (velhas + novas)

def _secao(txt, ini, fim=None):
    i = txt.find(ini)
    if i == -1:
        return ''
    i += len(ini)
    if fim:
        j = txt.find(fim, i)
        if j != -1:
            return txt[i:j]
    return txt[i:]

def _tabela_tributos_pgdas(texto):
    """Extrai a tabela de tributos (IRPJ/CSLL/.../Total) logo à frente de `texto`,
    reconhecendo dinamicamente quais colunas aparecem (formato atual OU o formato
    com CBS/IBS da Reforma, a partir de 2027) — sempre devolve TODAS as chaves
    conhecidas, com 0.0 nas que não aparecerem nesse extrato específico."""
    mm = re.search(_TRIB_HDR_RE, texto, re.S)
    out = {k: 0.0 for k in _TRIB_KEYS}
    if not mm:
        return out
    nomes = mm.group(1).split()
    chaves = [_TRIB_CHAVE.get(n, n.lower()) for n in nomes] + ['total']
    vals = re.findall(_MONEY_RE, texto[mm.end():mm.end() + 200])[:len(chaves)]
    for k, v in zip(chaves, vals):
        out[k] = _num(v)
    return out

def parse_pgdas_extrato(pdf_path):
    """Lê o Extrato do Simples Nacional (PGDAS-D, documento oficial gerado pela
    Receita Federal) em PDF e devolve os dados estruturados para o Painel do
    Simples Nacional: contribuinte, apuração do período (RPA/RBT12/RBA/RBAA),
    histórico mensal de receita (18 meses, já vem pronto no próprio extrato),
    atividades tributadas (pode haver mais de uma no mesmo PA — ex.: serviço
    com e sem retenção de ISS), totais consolidados por tributo e o DAS gerado."""
    with pdfplumber.open(pdf_path) as pdf:
        paginas = [p.extract_text() or '' for p in pdf.pages]
    txt = '\n'.join(paginas)
    # concatena tudo numa linha só: o PGDAS-D quebra células de tabela em linhas
    # separadas de forma inconsistente entre extratos — colapsar evita depender
    # da posição exata da quebra.
    flat = re.sub(r'[ \t]*\n[ \t]*', ' ', txt)

    def _mmm(pat):
        mm = re.search(pat, flat, re.S)
        if not mm:
            return {'interno': 0.0, 'externo': 0.0, 'total': 0.0}
        return {'interno': _num(mm.group(1)), 'externo': _num(mm.group(2)), 'total': _num(mm.group(3))}

    out = {}

    # ---- Cabeçalho do extrato ----
    m = re.search(r'Gerado em ([\d/]+ [\d:]+)', flat)
    extrato = {'gerado_em': m.group(1) if m else ''}
    m = re.search(r'Apurado em ([\d/]+ [\d:]+)', flat)
    extrato['apurado_em'] = m.group(1) if m else ''
    m = re.search(r'Apura[çc][ãa]o (Original|Retificadora)', flat)
    extrato['tipo_apuracao'] = m.group(1) if m else ''
    m = re.search(r'PGDAS-D \d+ Vers[ãa]o ([\d.]+)', flat)
    extrato['pgdas_versao'] = m.group(1) if m else ''
    out['extrato'] = extrato

    # ---- 1) Contribuinte ----
    m = re.search(r'CNPJ B[áa]sico:\s*([\d.]+)\s+Nome Empresarial:\s*(.+?)\s+Data de Abertura:', flat)
    contribuinte = {
        'cnpj_basico': m.group(1) if m else '',
        'nome_empresarial': m.group(2).strip() if m else '',
    }
    m = re.search(r'Data de Abertura:\s*([\d/]+)\s+Regime de Apura[çc][ãa]o:\s*(.+?)\s+Optante pelo Simples Nacional:\s*(Sim|N[ãa]o)', flat)
    if m:
        contribuinte['data_abertura'] = m.group(1)
        contribuinte['regime_apuracao'] = m.group(2).strip()
        contribuinte['optante_simples'] = m.group(3) == 'Sim'
    out['contribuinte'] = contribuinte

    # ---- 2) Apuração ----
    m = re.search(r'Informa[çc][õo]es da Apura[çc][ãa]o\s*(\d+)', flat)
    m_pa = re.search(r'Per[íi]odo de Apura[çc][ãa]o \(PA\):\s*(\d{2}/\d{4})', flat)
    out['apuracao'] = {'numero': m.group(1) if m else '', 'pa': m_pa.group(1) if m_pa else ''}

    # ---- 2.1 Discriminativo de Receitas ----
    rpa = _mmm(r'Receita Bruta do PA \(RPA\) - Compet[êe]ncia\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')')
    rbt12 = _mmm(r'anteriores ao PA\s*(?:\(RBT12\)\s*)?(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')(?:\s*\(RBT12\))?')
    rbt12p = _mmm(r'proporcionalizada\s*\(RBT12p\)\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')')
    rba = _mmm(r'ano-calend[áa]rio corrente \(RBA\)\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')')
    rbaa = _mmm(r'ano-calend[áa]rio anterior\s*(?:\(RBAA\)\s*)?(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')(?:\s*\(RBAA\))?')
    m = re.search(r'Limite de receita bruta proporcionalizado\s+(' + _MONEY_RE + r')\s+(' + _MONEY_RE + r')(?:\s+(' + _MONEY_RE + r'))?', flat)
    if m:
        vals = [g for g in m.groups() if g]
        limite = {'interno': _num(vals[0]), 'total': _num(vals[-1])}
    else:
        limite = {'interno': 0.0, 'total': 0.0}
    out['receitas'] = {'rpa': rpa, 'rbt12': rbt12, 'rbt12p': rbt12p, 'rba': rba, 'rbaa': rbaa,
                        'limite_proporcionalizado': limite}

    # ---- 2.2 Receitas Brutas Anteriores (histórico mensal — já vem pronto no extrato) ----
    bloco22 = _secao(txt, '2.2) Receitas Brutas Anteriores', '2.3)')
    bloco_interno = _secao(bloco22, '2.2.1) Mercado Interno', '2.2.2) Mercado Externo')
    bloco_externo = _secao(bloco22, '2.2.2) Mercado Externo')
    hist_interno = {mm_: _num(v) for mm_, v in re.findall(r'(\d{2}/\d{4})\s+(' + _MONEY_RE + r')', bloco_interno)}
    hist_externo = {mm_: _num(v) for mm_, v in re.findall(r'(\d{2}/\d{4})\s+(' + _MONEY_RE + r')', bloco_externo)}
    out['receitas_anteriores'] = {'interno': hist_interno, 'externo': hist_externo}

    # ---- 2.4 Fator r ----
    m = re.search(r'Fator r\s*=\s*(.+?)(?:\n|\.)', txt)
    out['fator_r'] = m.group(1).strip() if m else None

    # ---- 3) Estabelecimento ----
    m = re.search(r'CNPJ Estabelecimento:\s*([\d./-]+)', flat)
    m_mun = re.search(r'Munic[íi]pio:\s*(.+?)\s+UF:\s*(\w+)', flat)
    m_sub = re.search(r'Sublimite de Receita Anual \(R\$\):\s*(' + _MONEY_RE + r')', flat)
    m_imp = re.search(r'Impedido de recolher ICMS/ISS no DAS:\s*(Sim|N[ãa]o)', flat)
    out['estabelecimento'] = {
        'cnpj': m.group(1) if m else '',
        'municipio': m_mun.group(1).strip() if m_mun else '',
        'uf': m_mun.group(2) if m_mun else '',
        'sublimite_anual': _num(m_sub.group(1)) if m_sub else 0.0,
        'impedido_icms_iss': (m_imp.group(1) == 'Sim') if m_imp else False,
    }

    # ---- Atividades tributadas (pode haver mais de um bloco no mesmo PA) ----
    atividades = []
    # Tolerância a "Página N": quando o bloco de atividade cai bem na quebra de
    # página do PDF, o pdfplumber injeta o rodapé "Página N" entre o valor da
    # Receita Bruta Informada e o cabeçalho de tributos — achado real com um
    # extrato de Anexo III de 1 única atividade (RD TERRAPLANAGEM, PA 08/2026)
    # onde a lista de atividades saía vazia por causa disso.
    pat_ativ_cab = (r'Valor do D[ée]bito por Tributo para a Atividade \(R\$\):\s*(.+?)\s*'
                     r'Receita Bruta Informada:\s*R\$\s*(' + _MONEY_RE + r')\s*(?:P[áa]gina\s*\d+\s*)?' + _TRIB_HDR_RE)
    for bloco_m in re.finditer(pat_ativ_cab, flat):
        descricao = bloco_m.group(1).strip()
        nomes = bloco_m.group(3).split()
        chaves = [_TRIB_CHAVE.get(n, n.lower()) for n in nomes] + ['total']
        resto = flat[bloco_m.end():bloco_m.end() + 400]
        vals = re.findall(_MONEY_RE, resto)[:len(chaves)]
        tributos = {k: 0.0 for k in _TRIB_KEYS}
        for k, v in zip(chaves, vals):
            tributos[k] = _num(v)
        parcelas = [_num(v) for v in re.findall(r'Parcela \d+:\s*R\$\s*(' + _MONEY_RE + r')', resto)]
        anexo_m = _detectar_anexo(descricao)
        atividades.append({
            'descricao': descricao,
            'anexo': anexo_m,
            'receita_bruta_informada': _num(bloco_m.group(2)),
            'tributos': tributos,
            'parcelas': parcelas,
        })
    out['atividades'] = atividades
    for a in atividades:
        a['aliquota_oficial'] = calcular_aliquota_efetiva(rbt12['total'], a['anexo']) if a['anexo'] else None
    out['anexos_identificados'] = sorted({a['anexo'] for a in atividades if a['anexo']})

    # ---- Totais por Estabelecimento e da Empresa (3 tabelas cada: Declarado/Suspenso/Exigível) ----
    def _totais_3tabelas(bloco):
        decl = _secao(bloco, 'Total do D\u00e9bito Declarado', 'Total do D\u00e9bito com Exigibilidade Suspensa')
        susp = _secao(bloco, 'Total do D\u00e9bito com Exigibilidade Suspensa', 'Total do D\u00e9bito Exig\u00edvel')
        exig = _secao(bloco, 'Total do D\u00e9bito Exig\u00edvel')
        return {'declarado': _tabela_tributos_pgdas(decl), 'suspenso': _tabela_tributos_pgdas(susp),
                'exigivel': _tabela_tributos_pgdas(exig)}

    bloco_estab = _secao(flat, 'Informa\u00e7\u00f5es por Estabelecimento', '4) Total Geral da Empresa')
    m = re.search(r'Valor Informado:\s*(' + _MONEY_RE + r')', bloco_estab)
    out['totais_estabelecimento'] = {'valor_informado': _num(m.group(1)) if m else 0.0, **_totais_3tabelas(bloco_estab)}

    bloco_emp = _secao(flat, '4) Total Geral da Empresa', '5) Este item')
    out['totais_empresa'] = _totais_3tabelas(bloco_emp)

    # ---- 6) DAS gerado ----
    bloco_das = _secao(flat, '6) Informa\u00e7\u00f5es sobre DAS Gerado')
    m = re.search(r'N[úu]mero:\s*(\d+)', bloco_das)
    das_numero = m.group(1) if m else ''
    datas = re.findall(r'(\d{2}/\d{2}/\d{4})', _secao(bloco_das, das_numero, '6.1)')) if das_numero else []
    das_vencimento = datas[0] if datas else ''
    das_acolhimento = datas[1] if len(datas) >= 2 else das_vencimento
    m2 = re.search(
        r'IRPJ\s+(' + _MONEY_RE + r')\s+CSLL\s+(' + _MONEY_RE + r')\s+COFINS\s+(' + _MONEY_RE + r')\s+PIS/PASEP\s+(' + _MONEY_RE + r')\s+'
        r'INSS/CPP\s+(' + _MONEY_RE + r')\s+ICMS\s+(' + _MONEY_RE + r')\s+IPI\s+(' + _MONEY_RE + r')\s+ISS\s+(' + _MONEY_RE + r')',
        bloco_das)
    das_tributos = {}
    if m2:
        for i, k in enumerate(['irpj', 'csll', 'cofins', 'pis_pasep', 'inss_cpp', 'icms', 'ipi', 'iss']):
            das_tributos[k] = _num(m2.group(1 + i))
    m3 = re.search(r'Principal\s+(' + _MONEY_RE + r')\s+Multa\s+(' + _MONEY_RE + r')\s+Juros\s+(' + _MONEY_RE + r')\s+Total\s+(' + _MONEY_RE + r')', bloco_das)
    principal, multa, juros, total_das = (_num(m3.group(1)), _num(m3.group(2)), _num(m3.group(3)), _num(m3.group(4))) if m3 else (0.0, 0.0, 0.0, 0.0)

    bloco_61 = _secao(flat, '6.1)', '6.2)')
    _TRIB_DESTINO_ALT = r'IRPJ|CSLL|COFINS|PIS/Pasep|PIS|INSS/CPP|ICMS|IPI|ISS|CBS|IBS'
    destino = [{'tributo': t, 'valor': _num(v), 'ente': e.strip()} for t, v, e in re.findall(
        r'(' + _TRIB_DESTINO_ALT + r')\s+(' + _MONEY_RE + r')\s+(.+?)(?=\s*(?:' + _TRIB_DESTINO_ALT + r'|P\u00e1gina|$))', bloco_61)]
    status_arrecadacao = _secao(flat, 'Informa\u00e7\u00f5es da Arrecada\u00e7\u00e3o do DAS gerado nesta apura\u00e7\u00e3o').split('P\u00e1gina')[0].strip()

    out['das'] = {
        'numero': das_numero, 'vencimento': das_vencimento, 'data_limite_acolhimento': das_acolhimento,
        'tributos': das_tributos, 'principal': principal, 'multa': multa, 'juros': juros, 'total': total_das,
        'destino': destino, 'status_arrecadacao': status_arrecadacao,
    }

    # ---- Alíquota efetiva ----
    # Oficial (fórmula da LC 123, por Anexo — usa o 1º Anexo identificado; na
    # prática quase sempre há um só por empresa. Se vier vazio, faltou reconhecer
    # o texto "Anexo X" na descrição da atividade.)
    # Anexo "principal" pra alíquota do topo do painel: o da atividade de MAIOR
    # receita no período (mais representativo que só pegar o 1º em ordem alfabética
    # — achado real testando uma empresa com Comércio + Serviços misturados, onde
    # o Anexo I aparecia primeiro na ordenação mas a maior parte da receita era
    # do Anexo III).
    atividades_com_anexo = [a for a in atividades if a.get('anexo')]
    anexo_principal = (max(atividades_com_anexo, key=lambda a: a['receita_bruta_informada'])['anexo']
                        if atividades_com_anexo else None)
    out['aliquota_oficial'] = calcular_aliquota_efetiva(rbt12['total'], anexo_principal)
    # Realizada neste PA especificamente (Débito Exigível ÷ RPA) — pode divergir da
    # oficial quando há retenção/substituição tributária (ex.: ISS retido pelo tomador
    # não entra no DAS, então o total pago no mês fica menor que o teórico).
    rpa_total = rpa['total'] or 0.0
    out['aliquota_realizada'] = round((out['totais_empresa']['exigivel']['total'] / rpa_total * 100), 4) if rpa_total else 0.0

    return out


def _ler_sped(path):
    """Lê o SPED na codificação em que ele veio (UTF-8 ou Latin-1/ANSI, que é o padrão do PVA e do Domínio).
    Antes o arquivo era lido como UTF-8 com substituição: os acentos de um SPED em Latin-1 viravam "�" no arquivo
    corrigido (nomes no 0150, descrições no 0200, observações no 0460)."""
    raw = open(path, 'rb').read()
    try:
        return raw.decode('utf-8'), 'utf-8'
    except UnicodeDecodeError:
        return raw.decode('latin-1'), 'latin-1'


def _grava_sped(path, texto, enc):
    tmp = path + '.parcial'
    with open(tmp, 'w', encoding=enc, errors='replace', newline='') as fh:
        fh.write(texto)
    os.replace(tmp, path)


_C197_CAMPOS = 8   # leiaute do C197/D197 (Guia Prático): REG, COD_AJ, DESCR_COMPL_AJ, COD_ITEM, VL_BC_ICMS, ALIQ_ICMS, VL_ICMS, VL_OUTROS


def junta_c195_duplicados(texto):
    """C195/D195 repetido com o mesmo COD_OBS na mesma nota -> um só (PVA: "Duplicidade de ocorrência da chave COD_OBS").
    Acontecia quando a nota já tinha a observação (ex.: "|C195|1|CRÉDITO SIMPLES NACIONAL|", vinda do Domínio, sem o ajuste)
    e a correção incluía o crédito com outro "|C195|1||" + C197. Fica o primeiro C195 (com o texto, se algum tiver) e os
    C197/D197 de todos passam para baixo dele, na ordem em que estavam. Devolve (texto, quantidade de C195/D195 retirados)."""
    q = '\r\n' if '\r\n' in texto else '\n'
    linhas = texto.split(q)
    saida, n, i = [], 0, 0
    while i < len(linhas):
        r = linhas[i][1:5] if linhas[i][:1] == '|' else ''
        if r not in ('C195', 'D195'):
            saida.append(linhas[i])
            i += 1
            continue
        filho = r[0] + '197'
        corrida = []                                  # sequência contínua de C195/C197 (ou D195/D197) da mesma nota
        while i < len(linhas) and linhas[i][1:5] in (r, filho) and linhas[i][:1] == '|':
            corrida.append(linhas[i])
            i += 1
        grupos, ordem = {}, []                        # COD_OBS -> [linha C195, [filhos]]
        atual = None
        for l in corrida:
            c = l.split('|')
            if c[1] == r:
                k = c[2] if len(c) > 2 else ''
                if k in grupos:
                    n += 1
                    if len(c) > 3 and c[3].strip() and not (len(grupos[k][0].split('|')) > 3 and grupos[k][0].split('|')[3].strip()):
                        grupos[k][0] = l                # fica o C195 que tem o texto complementar
                else:
                    grupos[k] = [l, []]
                    ordem.append(k)
                atual = k
            elif atual is None:
                saida.append(l)                       # C197 sem C195 antes: fica como estava
            else:
                grupos[atual][1].append(l)
        for k in ordem:
            saida.append(grupos[k][0])
            saida.extend(grupos[k][1])
    return (q.join(saida), n) if n else (texto, 0)


def ajusta_campos_c197(texto):
    """C197/D197 com campos a mais (vazios ou zero) no fim -> deixa só os 8 do leiaute. Devolve (texto, quantidade)."""
    q = '\r\n' if '\r\n' in texto else '\n'
    linhas = texto.split(q)
    n = 0
    for i, l in enumerate(linhas):
        if l.startswith('|C197|') or l.startswith('|D197|'):
            c = l.split('|')
            campos = c[1:-1] if l.endswith('|') else c[1:]
            if len(campos) > _C197_CAMPOS and all(x in ('', '0', '0,00') for x in campos[_C197_CAMPOS:]):
                linhas[i] = '|' + '|'.join(campos[:_C197_CAMPOS]) + '|'
                n += 1
    return q.join(linhas), n


def confere_e110_ajustes(texto):
    """Confere os campos 03 (ajustes a débito) e 07 (ajustes a crédito) do E110 contra a soma dos ajustes dos documentos
    (C197, C597, C857, C897, D197, D737), pela regra do Guia Prático: 3º caractere do código 3/4/5 vai no campo 03 e 0/1/2
    no campo 07, com 4º caractere 0, 3, 4, 5, 6, 7 ou 8; documentos extemporâneos e cancelados ficam de fora.
    Devolve a lista de avisos (vazia se fecha)."""
    soma = {3: 0.0, 7: 0.0}
    sit = ''
    e110 = None
    for l in texto.splitlines():
        c = l.split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r in ('C100', 'D100'):
            sit = c[6] if len(c) > 6 else ''
        elif r in ('C500', 'C800', 'D700'):
            sit = c[5] if len(c) > 5 else ''
        elif r in ('C197', 'C597', 'C857', 'C897', 'D197', 'D737') and len(c) > 7:
            cod = c[2]
            if len(cod) >= 4 and cod[3] in '0345678' and sit not in ('01', '07', '10', '02', '03', '04', '05'):
                v = _num(c[7])
                if cod[2] in '345':
                    soma[3] += v
                elif cod[2] in '012':
                    soma[7] += v
        elif r == 'E110' and len(c) > 15:
            e110 = c
    avisos = []
    if e110:
        for campo, nome in ((3, 'campo 03 (ajustes a débito)'), (7, 'campo 07 (ajustes a crédito)')):
            inf = _num(e110[campo])
            if abs(inf - soma[campo]) > 0.01:
                avisos.append(f'E110 {nome} = R$ {_brl(inf)}, mas a soma dos ajustes das notas (C197/D197 e similares) é R$ {_brl(soma[campo])} '
                              f'(diferença de R$ {_brl(inf - soma[campo])}). O PVA cobra que esses valores sejam iguais: confira antes de transmitir.')
    return avisos


def _out(path, content):
    # Grava num temporário e renomeia: o Electron dá o processamento por concluído assim que o
    # arquivo de saída existe com conteúdo, e encerra o núcleo nessa hora. Com relatórios grandes,
    # gravar direto no destino deixava o arquivo pela metade (tela em branco / relatório cortado).
    tmp = path + '.parcial'
    with open(tmp, 'w', encoding='utf-8') as fh:
        fh.write(content)
    os.replace(tmp, path)

def main(argv):
    if len(argv) < 1:
        print('uso: fiscal_core.py [sped|conferencia|desoneracao|pgdas] ARQ.txt ...'); return 1
    modo = argv[0]

    # "pgdas" não depende de SPED nenhum — só do Extrato do PGDAS-D (PDF).
    # "ler-certificado" — lê um .pfx e devolve CNPJ/razão social/validade.
    if modo == 'ler-certificado':
        if len(argv) < 2:
            print('uso: fiscal_core.py ler-certificado CERTIFICADO.pfx --senha SENHA'); return 1
        args = argv[2:]

        def optc(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        senha = optc('--senha', '')
        try:
            info = ler_certificado_pfx(argv[1], senha)
        except Exception as e:
            info = {'erro': str(e)}
        if '--json' in args:
            _out(optc('--json', 'certificado.json'), json.dumps(info, ensure_ascii=False))
        print(json.dumps(info, ensure_ascii=False))
        return 0 if 'erro' not in info else 1

    # "planilha-auditoria" — Adaptação de planilhas (Admin): analisa ou gera o Excel no Modelo B.
    # Uso: planilha-auditoria <arquivo.xlsx> --acao analisar|gerar [--titulo T] --json saida.json
    #      planilha-auditoria - --acao analisar-lote|gerar-lote --entrada lista.json [--progresso p.json] --json saida.json
    if modo == 'planilha-auditoria':
        import planilha_auditoria as _pa
        args = argv[1:]

        def optp(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        saida = optp('--json', 'planilha.json')
        try:
            acao = optp('--acao', 'analisar')
            if acao in ('analisar-lote', 'gerar-lote'):
                with open(optp('--entrada'), encoding='utf-8') as fh:
                    ent = json.load(fh)
                res = {'itens': _pa.analisar_lote(ent) if acao == 'analisar-lote' else _pa.gerar_lote(ent, optp('--progresso'))}
            elif acao == 'gerar':
                res = _pa.gerar(args[0], _pa.saida_livre(args[0]), optp('--titulo', ''))
            else:
                res = _pa.analisar(args[0])
        except Exception as e:
            res = {'erro': str(e)}
        _out(saida, json.dumps(res, ensure_ascii=False))
        return 0 if 'erro' not in res else 1

    # "nfe-chave" — Consulta NF-e por chave (Admin): situação + XML (Ambiente Nacional) + DANFE.
    # Entrada: JSON {chaves, cnpj, empresa, pasta, baixar, ciencia, pdf}. Saída: JSON {itens: [...]}.
    # "situacao-sefaz" — Corretor: situação na SEFAZ (autorizada/cancelada/denegada) das NF-e/NFC-e/CT-e de ENTRADA do SPED.
    # Uso: situacao-sefaz <pfx> --senha S --sped ARQ.txt --cache situacoes.json [--progresso P] --json saida.json
    # O cache guarda cada chave; cancelada/denegada é definitivo, autorizada é consultada de novo depois de 12 h.
    if modo == 'conferencia-reler':
        # refaz o resultado da conferência de entradas já calculada (JSON) com a situação na SEFAZ das faltantes
        # (sem ler os XMLs de novo)
        args = argv[1:]

        def opt(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        with open(opt('--entrada'), encoding='utf-8') as fh:
            cf = json.load(fh)
        aplicar_situacao_faltantes(cf, _ler_situ(opt('--situacao')))
        if '--json' in args:
            _out(opt('--json', 'conf.json'), json.dumps(cf, ensure_ascii=False))
        if '--html' in args:
            _out(opt('--html', 'conf.html'), gerar_conferencia_html(cf, cf.get('compras_cfop'), cliente='--cliente' in args))
        return 0

    if modo == 'situacao-sefaz':
        import nfe_chave as _nc
        import manifestacao as _mf
        import cancel_entradas as _ce
        import time as _t
        from datetime import datetime as _dt, timezone as _tz
        args = argv[1:]

        def opts(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        saida, cache_p, prog = opts('--json', 'situacao.json'), opts('--cache'), opts('--progresso')
        try:
            texto = ''
            if opts('--chaves'):                # lista pronta (ex.: faltantes da Conferência NF-e × SPED)
                with open(opts('--chaves'), encoding='utf-8') as fh:
                    chaves = [c for c in json.load(fh) if re.fullmatch(r'\d{44}', str(c))]
            else:
                texto, _enc = _ler_sped(opts('--sped'))
            if opts('--chaves'):
                pass
            elif opts('--tipo') == 'saidas':     # notas emitidas pela empresa + números que faltam e têm XML anexado
                import saidas_sefaz as _ss
                from xml_entradas import ler_xmls as _lx
                _xm = _lx([opts('--xmls')])[0] if opts('--xmls') else {}
                chaves = _ss.chaves_para_consulta(texto, _xm)
            else:
                chaves = list(dict.fromkeys(_ce.chaves_entrada(texto)))
            cache = _ce.ler_situacoes(cache_p)
            agora = _dt.now(_tz.utc)

            def precisa(c):
                h = cache.get(c) or {}
                if h.get('situacao') in ('cancelada', 'denegada'):
                    return False
                if h.get('situacao') == 'autorizada':
                    try:
                        return (agora - _dt.fromisoformat(h.get('em'))).total_seconds() > 12 * 3600
                    except Exception:
                        return True
                return True
            faltam = [c for c in chaves if precisa(c)]
            mx = int(opts('--max', '0') or 0)
            res = {'total': len(chaves), 'faltavam': len(faltam), 'consultadas': 0, 'canceladas': 0, 'denegadas': 0, 'erros': 0,
                   'restam': max(0, len(faltam) - mx) if mx else 0}
            if mx:
                faltam = faltam[:mx]
            if faltam:
                cert_pem, key_pem, tmp_cert = _extrair_cert_chave_temp(args[0], opts('--senha', ''))
                try:
                    sess = _mf.sessao(cert_pem, key_pem)
                    for k, c in enumerate(faltam):
                        try:
                            r = _nc.situacao(sess, c)
                            ev = [e for e in (r.get('eventos') or []) if e.get('tipo') == '110111']
                            cache[c] = {'situacao': r.get('situacao') or 'erro', 'cstat': r.get('cstat', ''), 'motivo': r.get('motivo', ''),
                                        'quando': ev[-1].get('quando', '') if ev else '', 'em': agora.isoformat()}
                        except Exception as e1:
                            cache[c] = {'situacao': 'erro', 'motivo': str(e1)[:160], 'em': agora.isoformat()}
                        res['consultadas'] += 1
                        if prog and (k % 5 == 0 or k == len(faltam) - 1):
                            try:
                                with open(prog, 'w', encoding='utf-8') as fh:
                                    json.dump({'feitas': k + 1, 'total': len(faltam)}, fh)
                            except Exception:
                                pass
                        if (k + 1) % 25 == 0 and cache_p:     # guarda no meio do caminho (consulta longa)
                            with open(cache_p, 'w', encoding='utf-8') as fh:
                                json.dump({'itens': cache}, fh, ensure_ascii=False)
                        _t.sleep(0.25)
                finally:
                    import shutil as _sh
                    _sh.rmtree(tmp_cert, ignore_errors=True)
                if cache_p:
                    with open(cache_p, 'w', encoding='utf-8') as fh:
                        json.dump({'itens': cache}, fh, ensure_ascii=False)
            for c in chaves:
                st = (cache.get(c) or {}).get('situacao')
                res['canceladas'] += st == 'cancelada'
                res['denegadas'] += st == 'denegada'
                res['erros'] += st in (None, 'erro')
        except Exception as e:
            res = {'erro': str(e)}
        _out(saida, json.dumps(res, ensure_ascii=False))
        return 0 if 'erro' not in res else 1

    # "ncm-consulta" / "ncm-busca" — Consulta de NCM (descrição oficial, PIS/COFINS, IBS/CBS)
    # "analise-itens" — Análise de Itens (Admin): SPED do cliente × SPED do Domínio
    if modo == 'analise-itens':
        import analise_itens as _ai
        return _ai.main_cli(argv[1:])

    if modo in ('ncm-consulta', 'ncm-busca'):
        import consulta_ncm as _cn
        args = argv[1:]

        def opts(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        try:
            if modo == 'ncm-consulta':
                res = _cn.consultar(opts('--ncm', ''), tabela=opts('--tabela'))
            else:
                res = _cn.buscar(opts('--texto', ''), opts('--tabela'))
        except Exception as e:
            res = {'erro': str(e)}
        _out(opts('--json', 'ncm.json'), json.dumps(res, ensure_ascii=False))
        return 0

    if modo == 'nfe-chave':
        import nfe_chave as _nc
        args = argv[1:]

        def optn(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        saida = optn('--json', 'nfe_chave.json')
        try:
            with open(optn('--entrada'), encoding='utf-8') as fh:
                ent = json.load(fh)
            senha = optn('--senha', '')
            cert_pem, key_pem, tmp_cert = _extrair_cert_chave_temp(args[0], senha)
            try:
                itens = _nc.consultar(ent.get('chaves') or [], cert_pem, key_pem, args[0], senha, ent.get('cnpj', ''),
                                      ent.get('empresa', ''), cuf=ent.get('cuf', '11'), pasta_base=ent.get('pasta', ''),
                                      baixar=bool(ent.get('baixar', True)), com_ciencia=bool(ent.get('ciencia')),
                                      gerar_pdf=bool(ent.get('pdf', True)), progresso=optn('--progresso'))
            finally:
                import shutil as _sh
                _sh.rmtree(tmp_cert, ignore_errors=True)
            res = {'itens': itens}
        except Exception as e:
            res = {'erro': str(e)}
        _out(saida, json.dumps(res, ensure_ascii=False))
        return 0 if 'erro' not in res else 1

    # "manifestacao" — Consulta Manifestação NF-e (só consulta): situação na SEFAZ + manifestação do destinatário
    # por chave. Entrada: JSON com a lista de chaves. Saída: JSON {itens: [...]}. --progresso: arquivo {feitas, total}.
    if modo in ('manifestacao', 'manifestacao-chaves', 'manifestacao-xlsx'):
        import manifestacao as _mf
        args = argv[1:]

        def optm(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        saida = optm('--json', 'manifestacao.json')
        try:
            if modo == 'manifestacao':
                with open(optm('--entrada'), encoding='utf-8') as fh:
                    chaves = json.load(fh)
                cert_pem, key_pem, tmp_cert = _extrair_cert_chave_temp(args[0], optm('--senha', ''))
                try:
                    itens = _mf.consultar(chaves, cert_pem, key_pem, optm('--cnpj', ''), optm('--uf', '11'), progresso=optm('--progresso'))
                finally:
                    import shutil as _sh
                    _sh.rmtree(tmp_cert, ignore_errors=True)
                res = {'itens': itens}
            elif modo == 'manifestacao-chaves':
                arq = args[0]
                if arq.lower().endswith(('.xlsx', '.xlsm')):
                    from openpyxl import load_workbook
                    wb = load_workbook(arq, read_only=True, data_only=True)
                    linhas = []
                    for ws in wb.worksheets:
                        for row in ws.iter_rows(values_only=True):
                            for v in row:
                                if v is None:
                                    continue
                                if isinstance(v, (int, float)):
                                    v = f'{v:.0f}'
                                linhas.append(str(v))
                    texto = '\n'.join(linhas)
                else:
                    with open(arq, 'rb') as fh:
                        bruto = fh.read()
                    texto = bruto.decode('utf-8', 'replace') if bruto[:3] == b'\xef\xbb\xbf' or b'\xc3' in bruto else bruto.decode('latin-1')
                ok, _ruins = _mf.extrair_chaves(texto)
                res = {'chaves': ok}
            else:
                with open(optm('--entrada'), encoding='utf-8') as fh:
                    itens = json.load(fh)
                _mf.exportar_xlsx(itens, args[0], optm('--titulo', ''))
                res = {'ok': True}
        except Exception as e:
            res = {'erro': str(e)}
        _out(saida, json.dumps(res, ensure_ascii=False))
        return 0 if 'erro' not in res else 1

    # "ler-certificados-lote" — testa várias senhas candidatas em vários .pfx
    # de uma vez, num processo só. Entrada: JSON [{"caminho":..., "candidatas":[...]}].
    if modo == 'ler-certificados-lote':
        if len(argv) < 2:
            print('uso: fiscal_core.py ler-certificados-lote ENTRADA.json [--json SAIDA.json]'); return 1
        args = argv[2:]
        with open(argv[1], encoding='utf-8') as f:
            itens = json.load(f)
        resultados = testar_senhas_certificados(itens)
        if '--json' in args and args.index('--json') + 1 < len(args):
            _out(args[args.index('--json') + 1], json.dumps(resultados, ensure_ascii=False))
        print(json.dumps({'total': len(resultados), 'abertos': sum(1 for r in resultados if r['ok'])}))
        return 0

    # "nfse-pdf" — gera o PDF (DANFSe) de UM xml. "nfse-pdf-chave" — acha o xml pela chave
    # dentro da pasta da empresa e devolve o caminho do PDF (gera se ainda não existir).
    if modo == 'nfse-pdf':
        if len(argv) < 3:
            print('uso: fiscal_core.py nfse-pdf NOTA.xml SAIDA.pdf'); return 1
        import nfse_danfse
        nfse_danfse.xml_para_pdf(argv[1], argv[2])
        print(json.dumps({'pdf': argv[2]}, ensure_ascii=False))
        return 0
    if modo == 'nfse-pdf-chave':
        if len(argv) < 3:
            print('uso: fiscal_core.py nfse-pdf-chave PASTA_EMPRESA CHAVE [--json saida.json]'); return 1
        args = argv[3:]
        pb = args[args.index('--pasta-base') + 1] if '--pasta-base' in args and args.index('--pasta-base') + 1 < len(args) else None
        try:
            res = {'pdf': garantir_pdf_nfse(argv[1], argv[2], pasta_base=pb)}
        except Exception as e:
            res = {'erro': str(e)}
        if '--json' in args and args.index('--json') + 1 < len(args):
            _out(args[args.index('--json') + 1], json.dumps(res, ensure_ascii=False))
        print(json.dumps(res, ensure_ascii=False))
        return 0 if 'erro' not in res else 1

    # "efd-contribuicoes" — lê o arquivo e monta o painel de conferência completo.
    if modo == 'nfse-lote-relatorio':
        args = argv[1:]

        def optl(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        entrada, saida = optl('--entrada'), optl('--saida')
        if not entrada or not saida:
            print('uso: fiscal_core.py nfse-lote-relatorio --entrada dados.json --saida relatorio.html'); return 1
        import nfse_lote as _lote
        with open(entrada, 'r', encoding='utf-8') as fh:
            dados_lote = json.load(fh)
        _out(saida, _lote.gerar_relatorio_lote_html(dados_lote))
        print('Relatório do lote gerado:', saida)
        return 0

    # Módulos exclusivos do Admin (Radar de Oportunidades e Levantamento para a Legalização)
    if modo == 'radar-oportunidades':
        import oportunidades as _op
        return _op.main_cli(argv[1:])
    if modo == 'aud-tributacao':
        import auditoria_tributacao as _at
        return _at.main_cli(argv[1:])
    if modo == 'credito-estoque-cbs':           # Crédito presumido de CBS sobre o estoque de 31/12/2026 (LC 214, art. 381)
        import credito_estoque_cbs as _ce
        return _ce.main_cli(argv[1:])
    if modo == 'auditoria-tributaria':          # Auditoria Tributária do SPED (NCM e ICMS por produto, planilha do cliente)
        import auditoria_tributaria as _atr
        return _atr.main_cli(argv[1:])
    if modo == 'auditoria-sped':                # Auditoria do SPED Fiscal (entradas e saídas, RICMS/RO)
        import auditoria_sped as _as
        return _as.main_cli(argv[1:])
    if modo == 'conf-xlsx':
        import conf_xlsx as _cx
        return _cx.main_cli(argv[1:])
    if modo == 'lista-cnpjs':
        import lista_cnpjs as _lc
        return _lc.main_cli(argv[1:])
    if modo == 'integra':
        import integra_sn as _ig
        return _ig.main_cli(argv[1:])
    if modo == 'bi-excel':
        import bi_excel as _bi
        return _bi.main_cli(argv[1:])
    if modo == 'credito-maca':
        import credito_maca as _cm
        return _cm.main_cli(argv[1:])
    if modo == 'mit-ler':
        import mit as _mit
        return _mit.main_cli(argv[1:])
    if modo == 'frete-pis':
        import frete_pis as _fp
        return _fp.main_cli(argv[1:])
    if modo == 'apuracao-rtc':
        import apuracao_rtc as _rtc
        return _rtc.main_cli(argv[1:])
    if modo == 'inutilizar-nfe':
        import inutilizar_nfe as _inz
        return _inz.main_cli(argv[1:])
    if modo == 'beneficios-saidas':
        import beneficios_saidas as _bsa
        return _bsa.main_cli(argv[1:])
    if modo == 'inutilizadas':
        import inutilizadas as _inu
        return _inu.main_cli(argv[1:])
    if modo == 'revisao-saidas':          # Revisão das notas de saída (só Admin)
        import revisao_saidas as _rvs
        return _rvs.main_cli(argv[1:])
    if modo == 'apuracao-icms':           # Apuração do ICMS a partir do SPED (modelo do PVA ou do FiscoCont+)
        import apuracao_icms_rel as _apu
        return _apu.main_cli(argv[1:])
    if modo == 'planejamento':            # Planejamento Tributário · hoje × Reforma (só Admin)
        import planejamento as _pla
        return _pla.main_cli(argv[1:])
    if modo == 'ncm-suspeito':            # NCM suspeito no cadastro de produtos (só Admin)
        import ncm_suspeito as _nsu
        return _nsu.main_cli(argv[1:])
    if modo == 'dfe-notas':
        import dfe_notas as _dfn
        return _dfn.main_cli(argv[1:])
    if modo == 'publicar-zip':
        import publicar_zip as _pz
        return _pz.main_cli(argv[1:])
    if modo == 'dfe-relatorio':
        import dfe_relatorio as _dfr
        return _dfr.main_cli(argv[1:])
    if modo in ('reinf-xml', 'reinf-lista'):
        import reinf as _rf
        return _rf.main_cli([modo.split('-')[1]] + argv[1:])
    if modo == 'dfe-extrair':
        import dfe_notas as _dfn
        return _dfn.main_cli(['extrair'] + argv[1:])
    if modo == 'auditoria-icms-am':
        import auditoria_am as _am
        return _am.main_cli(argv[1:])
    if modo == 'simples-ro':
        import simples_ro as _sr
        return _sr.main_cli(argv[1:])
    if modo == 'estoque-st':
        import estoque_st as _est
        return _est.main_cli(argv[1:])
    if modo == 'valor-xml':
        import valor_xml as _vx
        return _vx.main_cli(argv[1:])
    if modo == 'difal-ro':
        import difal_ro as _dr
        return _dr.main_cli(argv[1:])
    if modo in ('icms-credito', 'listar-notas-xml'):
        import icms_credito as _icr
        return _icr.main_cli(argv)
    if modo == 'danfe':
        import danfe as _danfe
        return _danfe.main_cli(argv)
    if modo == 'substituir-lmc':
        import lmc as _lmc
        return _lmc.main_cli(argv)
    if modo == 'analise-pop':
        import analise_pop as _pop
        return _pop.main_cli(argv[1:])
    if modo == 'pop-texto':
        import json as _js
        import pdfplumber as _pp
        _a = argv[argv.index('--pdf') + 1]
        _o = argv[argv.index('--json') + 1]
        with _pp.open(_a) as _pdf:
            _t = '\n\n'.join((pg.extract_text() or '') for pg in _pdf.pages)
            _np = len(_pdf.pages)
        with open(_o, 'w', encoding='utf-8') as _fh:
            _js.dump({'texto': _t, 'paginas': _np}, _fh, ensure_ascii=False)
        return 0
    if modo == 'analisar-tudo':
        import analisar_tudo as _tudo
        return _tudo.main_cli(argv[1:])
    if modo == 'combustivel-cfop':
        import combustivel_cfop as _cc
        return _cc.main_cli(argv[1:])
    if modo == 'unidade-xml':
        import unidade_xml as _ux
        return _ux.main_cli(argv[1:])
    if modo == 'desconto-xml':
        import desconto_xml as _dx
        return _dx.main_cli(argv[1:])
    if modo == 'cad-0200':
        import cadastro_0200 as _c2
        return _c2.main_cli(argv[1:])
    if modo == 'acum-7000':
        import acumulador_despesa as _ad
        return _ad.main_cli(argv[1:])
    if modo == 'icms-xml':
        import icms_xml as _ix
        return _ix.main_cli(argv[1:])
    if modo == 'lote-sped':
        import lote_sped as _ls
        return _ls.main_cli(argv[1:])
    if modo == 'monofasico':
        import monofasico as _mf
        return _mf.main_cli(argv)
    if modo == 'evolucao-tributaria':
        import evolucao_tributaria as _ev
        return _ev.main_cli(argv[1:])
    if modo == 'legalizacao-levantamento':
        import legalizacao as _lg
        return _lg.main_cli(argv[1:])

    if modo == 'efd-cliente':
        if len(argv) < 2:
            print('uso: fiscal_core.py efd-cliente ARQUIVO.txt [--anterior MES_ANTERIOR.txt] [--opcoes opcoes.json] --html saida.html [--html-estatico saida_pdf.html] [--json meta.json]'); return 1
        args = argv[2:]

        def optk(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        import efd_contribuicoes as _efd
        import efd_cliente as _cl
        try:
            dados_c = _efd.parse_efd_contribuicoes(argv[1])
            anterior_c = _efd.parse_efd_contribuicoes(optk('--anterior')) if optk('--anterior') else None
            opcoes_c = {}
            if optk('--opcoes'):
                with open(optk('--opcoes'), 'r', encoding='utf-8') as fh:
                    opcoes_c = json.load(fh)
            if not opcoes_c.get('logo'):
                opcoes_c['logo'] = _logo_uri()
            res_c = _cl.gerar_relatorio_cliente(dados_c, anterior_c, opcoes_c)
        except Exception as e:
            erro = {'erro': f'Não consegui gerar o relatório do cliente: {e}'}
            if optk('--json'):
                _out(optk('--json'), json.dumps(erro, ensure_ascii=False))
            print(json.dumps(erro, ensure_ascii=False))
            return 1
        _out(optk('--html', 'relatorio_cliente.html'), res_c['html'])
        if optk('--html-estatico'):
            _out(optk('--html-estatico'), res_c['html_estatico'])
        if optk('--json'):
            _out(optk('--json'), json.dumps({'avisos': res_c['avisos'], 'resumo': res_c['resumo']}, ensure_ascii=False))
        print('Relatório do cliente gerado')
        return 0

    if modo == 'efd-creditos':                    # 2.6.10: Controle de Créditos (1100/1500 do mês atual × mês anterior)
        args = argv[1:]

        def optk(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        jsn = optk('--json', 'creditos.json')
        try:
            import efd_creditos as _cr
            _cr.rodar(optk('--anterior'), optk('--atual'), jsn, optk('--saida'))
        except Exception as e:
            _out(jsn, json.dumps({'erro': f'Não consegui conferir os créditos: {e}'}, ensure_ascii=False))
            return 1
        return 0

    if modo == 'efd-corrigir':
        if len(argv) < 2:
            print('uso: fiscal_core.py efd-corrigir ARQUIVO.txt [--pva ERROS.pdf] --saida CORRIGIDO.txt [--painel-html relatorio.html] [--json resumo.json]'); return 1
        args = argv[2:]

        def optc(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        import efd_corretor as _corr
        try:
            xmls = None
            if optc('--xml-lista'):                 # 2.4.56: XMLs das NF-e de saída (lista de caminhos em JSON: arquivos, pastas, .zip)
                with open(optc('--xml-lista'), 'r', encoding='utf-8') as fh:
                    xmls = [x for x in json.load(fh) if isinstance(x, str)]
            _corr.corrigir_arquivo(argv[1], optc('--pva'), optc('--saida', 'efd_corrigido.txt'), optc('--painel-html'), optc('--json'), optc('--conta-ajuste', ''),
                                   optc('--conta-uso', '359'), optc('--conta-entrada', '55'), '--itens-genericos' in args,
                                   '--incluir-0500' in args, '--incluir-0900' in args, xmls, '--nfce-06-918' in args)
        except Exception as e:
            res = {'erro': f'Não consegui corrigir esse arquivo: {e}'}
            if '--json' in args:
                _out(optc('--json', 'corrigir.json'), json.dumps(res, ensure_ascii=False))
            print(json.dumps(res, ensure_ascii=False))
            return 1
        print('EFD-Contribuições corrigida:', optc('--saida', 'efd_corrigido.txt'))
        return 0

    if modo == 'efd-contribuicoes':
        if len(argv) < 2:
            print('uso: fiscal_core.py efd-contribuicoes ARQUIVO.txt [--empresa NOME] [--painel-html saida.html] [--json saida.json]'); return 1
        args = argv[2:]

        def opte(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        import efd_contribuicoes as _efd
        try:
            dados = _efd.parse_efd_contribuicoes(argv[1])
        except Exception as e:
            res = {'erro': f'Não consegui ler esse arquivo como EFD-Contribuições: {e}'}
            if '--json' in args:
                _out(opte('--json', 'efd.json'), json.dumps(res, ensure_ascii=False))
            print(json.dumps(res, ensure_ascii=False))
            return 1
        empresa_nome = opte('--empresa') or dados['empresa']['nome']
        conf_html = ''
        if opte('--dominio-entradas') or opte('--dominio-saidas'):
            import efd_conferencia as _conf
            try:
                conf_html = _conf.html_conferencia(_conf.conferir(argv[1], opte('--dominio-entradas'), opte('--dominio-saidas')))
            except Exception as e:
                conf_html = f'<div class="aviso"><b>Não foi possível conferir com o Domínio.</b> {e}</div>'
        # redução linear (LC 224/2025): conferência interna, só no painel (nunca no relatório do cliente)
        rl_resumo = None
        try:
            import efd_reducao_linear as _rl
            _rlx = _rl.conferir(argv[1])
            conf_html = _rl.html_reducao(_rlx) + conf_html
            rl_resumo = _rl.resumo_alerta(_rlx)
        except Exception as e:
            conf_html = f'<div class="aviso"><b>Não foi possível conferir a redução linear (LC 224/2025).</b> {e}</div>' + conf_html
        if '--painel-html' in args:
            _out(opte('--painel-html', 'painel_efd.html'), _efd.gerar_painel_efd_html(dados, empresa_nome, conf_html))
        resumo = {
            'empresa': dados['empresa'], 'receita_total': dados['receita_bruta']['valor'],
            'pis_a_recolher': dados['pis']['consolidacao']['total_a_recolher'],
            'cofins_a_recolher': dados['cofins']['consolidacao']['total_a_recolher'],
            # saldo credor declarado (campo "saldo a transportar" do M100/M500): a tela avisa o escritório antes de gerar o relatório do cliente
            'saldo_credor_pis': round(sum(x['saldo_a_transportar'] for x in dados['pis']['creditos']), 2),
            'saldo_credor_cofins': round(sum(x['saldo_a_transportar'] for x in dados['cofins']['creditos']), 2),
            'reducao_linear': rl_resumo,
        }
        if '--json' in args:
            _out(opte('--json', 'efd.json'), json.dumps(resumo, ensure_ascii=False))
        print(json.dumps(resumo, ensure_ascii=False))
        return 0

    # "baixar-nfse" — roda o download de NFS-e via ADN pra uma empresa/período.
    if modo == 'testar-procuracao':
        args = argv[2:]

        def optp(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        r = testar_procuracao_adn(argv[1], optp('--senha', ''), optp('--cnpj-consulta', ''), homologacao=('--homologacao' in args))
        _out(optp('--json', 'teste_procuracao.json'), json.dumps(r, ensure_ascii=False))
        return 0

    if modo == 'baixar-nfse':
        if len(argv) < 2:
            print('uso: fiscal_core.py baixar-nfse CERTIFICADO.pfx --senha SENHA --empresa NOME --cnpj CNPJ --pasta PASTA_BASE --inicio AAAA-MM-DD --fim AAAA-MM-DD [--nsu N] [--homologacao] [--json saida.json]'); return 1
        args = argv[2:]

        def optb(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        resultado = baixar_nfse_adn(
            cert_path=argv[1], senha=optb('--senha', ''),
            data_inicial=optb('--inicio'), data_final=optb('--fim'),
            pasta_base=optb('--pasta'), nome_empresa=optb('--empresa'), cnpj_empresa=optb('--cnpj', ''),
            nsu_inicial=int(optb('--nsu', '0')), homologacao=('--homologacao' in args),
            gerar_pdf=('--sem-pdf' not in args), cnpj_consulta=optb('--cnpj-consulta'),
        )
        if '--json' in args:
            _out(optb('--json', 'resultado_nfse.json'), json.dumps(resultado, ensure_ascii=False))
        print(json.dumps(resultado, ensure_ascii=False))
        return 0 if not resultado.get('erro') else 1

    # "analisar-nfse" — lê os XMLs de NFS-e já baixados (recursivo) e monta
    # o painel de com×sem retenção e top parceiros.
    if modo == 'analisar-nfse':
        if len(argv) < 2:
            print('uso: fiscal_core.py analisar-nfse PASTA --cnpj CNPJ_EMPRESA [--empresa NOME] [--inicio AAAA-MM-DD] [--fim AAAA-MM-DD] [--painel-html saida.html] [--json saida.json]'); return 1
        args = argv[2:]

        def opta(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        pasta = argv[1]
        if opta('--pasta-base'):
            base, nome = opta('--pasta-base'), opta('--empresa', os.path.basename(os.path.normpath(pasta)))
            try:
                migrar_para_mes(base, nome)
            except OSError:
                pass
            caminhos = []
            for r in pastas_empresa_nfse(base, nome, opta('--inicio'), opta('--fim')):
                caminhos += glob.glob(os.path.join(glob.escape(r), '**', '*.xml'), recursive=True)
        else:
            caminhos = glob.glob(os.path.join(glob.escape(pasta), '**', '*.xml'), recursive=True)
        dados = analisar_nfse(caminhos, opta('--cnpj', ''), data_inicial=opta('--inicio'), data_final=opta('--fim'))
        empresa_nome = opta('--empresa', '')
        if '--json' in args:
            _out(opta('--json', 'analise_nfse.json'), json.dumps(dados, ensure_ascii=False))
        if '--painel-html' in args:
            _out(opta('--painel-html', 'painel_nfse.html'), gerar_painel_nfse_html(dados, empresa_nome))
        print(json.dumps({k: v for k, v in dados.items() if k not in ('notas_com_retencao', 'notas_sem_retencao')}, ensure_ascii=False))
        return 0

    if modo == 'pgdas':
        if len(argv) < 2:
            print('uso: fiscal_core.py pgdas EXTRATO.pdf [--json saida.json] [--html saida.html]'); return 1
        args = argv[2:]

        def optp(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        dados = parse_pgdas_extrato(argv[1])
        if '--json' in args:
            _out(optp('--json', 'pgdas.json'), json.dumps(dados, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            historico = None
            hist_path = optp('--historico')
            if hist_path and os.path.exists(hist_path):
                with open(hist_path, 'r', encoding='utf-8') as fh:
                    historico = json.load(fh)
            _out(optp('--html', 'pgdas.html'), gerar_pgdas_html(dados, historico))
            print('Painel do Simples Nacional HTML gerado')
        if '--json' not in args and '--html' not in args:
            print(json.dumps(dados, ensure_ascii=False, indent=2))
        return 0

    # "visualizar-sped" (Admin) — mostra TODOS os dados de um SPED (original ou
    # já corrigido), sem mexer em nada.
    if modo == 'visualizar-sped':
        if len(argv) < 2:
            print('uso: fiscal_core.py visualizar-sped SPED.txt --html visualizacao.html [--empresa "Nome"] [--periodo "08/2026"]'); return 1
        args = argv[2:]

        def optv(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        texto, _enc = _ler_sped(argv[1])
        html = gerar_visualizacao_sped_html(texto, optv('--empresa', ''), optv('--periodo', ''))
        _out(optv('--html', 'visualizacao.html'), html)
        print('Visualização do SPED gerada')
        return 0

    # "corrigir" (módulo restrito ao Admin) também não precisa do parse_sped —
    # trabalha direto no texto bruto, porque precisa preservar tudo que não for
    # explicitamente corrigido, byte a byte (inclusive a quebra de linha \r\n).
    if modo == 'corrigir':
        if len(argv) < 2:
            print('uso: fiscal_core.py corrigir SPED.txt --saida CORRIGIDO.txt [--cest 1705500,0000000,...] [--json resumo.json]'); return 1
        args = argv[2:]

        def optc(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        texto, enc = _ler_sped(argv[1])
        cest_str = optc('--cest', '')
        cest_invalidos = [c.strip() for c in cest_str.split(',') if c.strip()]
        corrigido, resumo = corrigir_sped_fiscal(texto, cest_invalidos)
        corrigido, resumo['c197_campos_ajustados'] = ajusta_campos_c197(corrigido)
        resumo['avisos'] = confere_e110_ajustes(corrigido)
        saida = optc('--saida', 'sped_corrigido.txt')
        _grava_sped(saida, corrigido, enc)      # mesma codificação do arquivo de origem
        # o dashboard é gravado antes do resumo: quem espera pelo .json já encontra o HTML pronto
        if '--html' in args:
            import corretor_dash as _cd
            _out(optc('--html', 'corretor.html'), _cd.gerar_html(texto, corrigido, resumo, _logo_uri()))
        if '--json' in args:
            _out(optc('--json', 'resumo.json'), json.dumps(resumo, ensure_ascii=False))
        print('SPED corrigido gerado:', saida)
        print('resumo:', json.dumps(resumo, ensure_ascii=False))
        return 0

    # Dashboard em lote (só Admin): vários SPEDs (meses e filiais da mesma empresa) num dashboard só
    if modo == 'dash-lote':
        args = argv[1:]

        def optl(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        import dashboard_lote
        with open(optl('--lista'), encoding='utf-8') as fh:
            caminhos = json.load(fh)
        dados = dashboard_lote.montar(caminhos, parse_sped)
        _out(optl('--html', 'dash_lote.html'), dashboard_lote.gerar_html(dados, _logo_uri()))
        if optl('--json'):
            _out(optl('--json'), json.dumps({'resumo': dados['resumo'], 'avisos': dados['avisos']}, ensure_ascii=False))
        print('Dashboard em lote gerado')
        return 0

    # "desoneracao" não depende de SPED nenhum — só dos XMLs de entrada.
    if modo == 'desoneracao':
        args = argv[1:]

        def optd(name, default=None):
            return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
        xml_arg = optd('--xmls')
        caminhos = [c for c in xml_arg.split(os.pathsep) if c] if xml_arg else []
        xmls = coletar_xmls(caminhos)
        cf = conferencia_desoneracao(xmls)
        if '--json' in args:
            _out(optd('--json', 'deson.json'), json.dumps(cf, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            _out(optd('--html', 'deson.html'), gerar_desoneracao_html(cf))
            print('Desoneração HTML gerada')
        return 0

    if len(argv) < 2:
        print('uso: fiscal_core.py [sped|conferencia] ARQ.txt ...'); return 1
    sped_path = argv[1]
    args = argv[2:]

    def opt(name, default=None):
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

    sped = parse_sped(sped_path)

    if modo == 'sped':
        if '--json' in args:
            data = {k: v for k, v in sped.items() if k not in ('entradas_index', 'saidas_index', 'cfop_por_chave', 'cst_por_chave', 'itens_c170', 'ncm_por_item', 'produtos')}
            _out(opt('--json', 'sped.json'), json.dumps(data, ensure_ascii=False))
            print('JSON gerado')
        if '--dashboard-html' in args:
            if '--cliente' in args:   # modelo do cliente (exportação HTML/PDF); a tela do sistema segue com o dashboard atual
                import dashboard_cliente
                _out(opt('--dashboard-html', 'dashboard.html'), dashboard_cliente.gerar(sped, _logo_uri(branca=True)))
            else:
                _out(opt('--dashboard-html', 'dashboard.html'), gerar_dashboard_sped_html(sped))
            print('Dashboard HTML gerado')
        if '--documentos-html' in args:
            _out(opt('--documentos-html', 'documentos.html'), gerar_documentos_html(sped))
            print('Documentos HTML gerado')
        if '--totais-json' in args:
            # só os totais do mês, para o app do celular (nada de notas, itens ou participantes)
            emp, ap = sped.get('empresa') or {}, sped.get('apuracao') or {}
            ini = (emp.get('periodo_ini') or '').split('/')
            tot = {'cnpj': re.sub(r'\D', '', emp.get('cnpj') or ''), 'comp': f'{ini[2]}-{ini[1]}' if len(ini) == 3 else '',
                   'faturamento': round(float(sped.get('faturamento_bruto') or 0), 2), 'debitos': round(float(ap.get('debitos') or 0), 2),
                   'creditos': round(float(ap.get('creditos') or 0), 2), 'recolher': round(float(ap.get('icms_recolher') or 0), 2),
                   'aliquota': round(float(sped.get('aliquota_efetiva') or 0), 2)}
            _out(opt('--totais-json', 'totais.json'), json.dumps(tot, ensure_ascii=False))
        return 0

    if modo == 'preparar-inclusao':
        texto, _enc = _ler_sped(sped_path)
        xml_arg = opt('--xmls')
        caminhos = [c for c in xml_arg.split(os.pathsep) if c] if xml_arg else []
        xmls = coletar_xmls(caminhos)
        cf = conferencia(sped, xmls, situ=_ler_situ(opt('--situacao')))   # canceladas na SEFAZ não entram
        preparadas = []
        emp = _cnpj_0000(texto)
        for falt in cf['faltantes']:
            nota = falt
            propria = _entrada_propria(nota, emp)
            cod_part = busca_cod_part_por_cnpj(texto, nota.get('dest_cnpj', '') if propria else nota.get('cnpj', ''))
            itens = parse_xml_itens(falt['caminho'])
            for it in itens:
                it['cod_nat'] = _MAPA_COD_NAT_POR_CFOP.get(it['cfop_entrada'])
            pronta = bool(cod_part) and all(it['cfop_entrada'] and it['cst_icms'] and it['cod_nat'] for it in itens)
            preparadas.append({
                'caminho': falt['caminho'], 'chave': nota.get('chave'), 'nnf': nota.get('nnf'),
                'fornecedor': nota.get('fornecedor'), 'cnpj': nota.get('cnpj'), 'data': nota.get('data'),
                'valor': nota.get('vnf'), 'cod_part': cod_part, 'itens': itens, 'pronta': pronta,
            })
        resultado = {'total': len(preparadas), 'notas': preparadas}
        if '--json' in args:
            _out(opt('--json', 'preparadas.json'), json.dumps(resultado, ensure_ascii=False))
            print('JSON gerado')
        else:
            print(json.dumps(resultado, ensure_ascii=False))
        return 0

    if modo == 'incluir-notas':
        texto, enc_sped = _ler_sped(sped_path)
        entrada_path = opt('--entrada')
        if not entrada_path:
            print('uso: fiscal_core.py incluir-notas SPED.txt --entrada notas.json --saida SAIDA.txt [--json resumo.json]'); return 1
        with open(entrada_path, 'r', encoding='utf-8') as fh:
            notas_entrada = json.load(fh)
        notas_para_incluir = []
        for ne in notas_entrada:
            nota = parse_xml(ne['caminho'])
            itens = parse_xml_itens(ne['caminho'])
            for it, override in zip(itens, ne.get('itens', [])):
                if override.get('cfop_entrada'):
                    it['cfop_entrada'] = override['cfop_entrada']
                if override.get('cst_icms'):
                    it['cst_icms'] = override['cst_icms']
                it['cod_nat'] = override.get('cod_nat') or _MAPA_COD_NAT_POR_CFOP.get(it['cfop_entrada'])
            notas_para_incluir.append({'nota': nota, 'itens': itens})
        texto_final, resumo = adicionar_notas_ao_sped(texto, notas_para_incluir)
        saida = opt('--saida', 'sped_com_notas.txt')
        _grava_sped(saida, texto_final, enc_sped)
        if '--json' in args:
            _out(opt('--json', 'resumo_inclusao.json'), json.dumps(resumo, ensure_ascii=False))
        print('SPED com notas incluídas gerado:', saida)
        print('resumo:', json.dumps(resumo, ensure_ascii=False))
        return 0

    if modo == 'conferencia':
        xml_arg = opt('--xmls')
        caminhos = []
        if xml_arg:
            caminhos = [c for c in xml_arg.split(os.pathsep) if c]
        xmls = coletar_xmls(caminhos)
        cf = conferencia(sped, xmls, situ=_ler_situ(opt('--situacao')))
        cf['compras_cfop'] = sped['compras_cfop']
        # empresa do Acre: DIFAL de uso e consumo e ativo, só informativo (pago por notificação, fora da EFD)
        try:
            texto_ac, _enc = _ler_sped(sped_path)
            if '|0000|' in texto_ac[:600] and texto_ac.split('|0000|', 1)[1].split('|')[7:8] == ['AC']:
                import difal_ac as _dac
                from xml_entradas import ler_xmls as _ler_xe
                _xd, _l, _e = _ler_xe(caminhos)
                cf['difal_ac'] = _dac.informativo(texto_ac, _xd)
        except Exception as _ex:
            cf['difal_ac_erro'] = str(_ex)
        if '--json' in args:
            _out(opt('--json', 'conf.json'), json.dumps(cf, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            _out(opt('--html', 'conf.html'), gerar_conferencia_html(cf, sped['compras_cfop'], cliente='--cliente' in args))
            print('Conferência HTML gerada')
        return 0

    if modo == 'conferencia-saidas':
        xml_arg = opt('--xmls')
        caminhos = []
        if xml_arg:
            caminhos = [c for c in xml_arg.split(os.pathsep) if c]
        xmls = coletar_xmls(caminhos)
        cf = conferencia_saidas(sped, xmls)
        cf['vendas_cfop'] = sped['vendas_cfop']
        if '--json' in args:
            _out(opt('--json', 'conf_saidas.json'), json.dumps(cf, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            _out(opt('--html', 'conf_saidas.html'), gerar_conferencia_saidas_html(cf, sped['vendas_cfop'], cliente='--cliente' in args))
            print('Conferência de saídas HTML gerada')
        return 0

    if modo == 'frete':
        xml_arg = opt('--xmls')
        caminhos = []
        if xml_arg:
            caminhos = [c for c in xml_arg.split(os.pathsep) if c]
        xmls = coletar_xmls(caminhos)
        cf = conferencia_frete(sped, xmls)
        if '--json' in args:
            _out(opt('--json', 'frete.json'), json.dumps(cf, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            _out(opt('--html', 'frete.html'), gerar_frete_html(cf))
            print('Classificação de Frete HTML gerada')
        return 0

    if modo == 'classificacao':
        cf = conferencia_classificacao(sped)
        if '--json' in args:
            _out(opt('--json', 'classificacao.json'), json.dumps(cf, ensure_ascii=False))
            print('JSON gerado')
        if '--html' in args:
            _out(opt('--html', 'classificacao.html'), gerar_classificacao_html(cf))
            print('Auditor de Classificação Fiscal HTML gerado')
        return 0

    print('modo inválido:', modo)
    return 1

def gerar_pgdas_html(dados, historico=None):
    """Painel do Simples Nacional pro cliente ver a situação da empresa —
    conta por conta, sempre gerado a partir de um Extrato do PGDAS-D já
    parseado (`parse_pgdas_extrato`). `historico` (opcional): lista de
    {pa, aliquota_efetiva} de competências anteriores já salvas na nuvem,
    do mais antigo pro mais recente — usada só pra calcular o delta vs o
    mês anterior (a evolução do faturamento já vem de dentro do próprio
    extrato, não depende de histórico salvo)."""
    contrib = dados['contribuinte']
    apur = dados['apuracao']
    rec = dados['receitas']
    estab = dados['estabelecimento']
    atividades = dados.get('atividades', [])
    das = dados['das']
    aliq = dados.get('aliquota_oficial')
    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''

    anexo_txt = '/'.join(dados.get('anexos_identificados') or ['?'])
    faixa_txt = f"{aliq['faixa']}ª faixa" if aliq else '—'
    aliq_efetiva = aliq['aliquota_efetiva'] if aliq else 0.0

    delta_html = ''
    if historico:
        anterior = historico[-1]
        d = round(aliq_efetiva - anterior.get('aliquota_efetiva', aliq_efetiva), 2)
        sinal = '+' if d >= 0 else ''
        cor = '#ff9d9d' if d > 0 else '#a8ffcf'
        delta_html = f'<div style="font-size:12.5px;font-weight:700;color:{cor}">{sinal}{_brl(d)} p.p. vs mês anterior</div>'

    hist_interno = dados.get('receitas_anteriores', {}).get('interno', {})
    def _chave_mes(mp):
        mm, yy = mp.split('/')
        return (yy, mm)
    meses_ordenados = sorted(hist_interno.items(), key=lambda kv: _chave_mes(kv[0]))
    ultimos12 = meses_ordenados[-12:] if len(meses_ordenados) >= 2 else []
    maxf = max((v for _, v in ultimos12), default=1) or 1
    bars = ''
    bw, gap = 48, 14
    x = 0
    for i, (mes, val) in enumerate(ultimos12):
        h = val / maxf * 190
        mm, yy = mes.split('/')
        rotulo = f'{mm}/{yy[2:]}'
        bars += (f'<div style="position:absolute;left:{x}px;bottom:0;width:{bw}px;height:{h:.0f}px;'
                 f'background:linear-gradient(180deg,#3a7bd5,var(--navy));border-radius:6px 6px 0 0;'
                 f'animation:growup .7s {0.05*i:.2f}s cubic-bezier(.22,1,.36,1) backwards"></div>'
                 f'<div style="position:absolute;left:{x}px;bottom:-22px;width:{bw}px;text-align:center;font-size:9.5px;color:var(--ink2)">{rotulo}</div>'
                 f'<div style="position:absolute;left:{x}px;bottom:{h+6:.0f}px;width:{bw}px;text-align:center;font-size:8.5px;font-weight:700;color:var(--navy);white-space:nowrap">{_brl(val)}</div>')
        x += bw + gap
    total_w = max(x - gap, bw)

    tot = dados['totais_empresa']['exigivel']
    labels_tributo = [('IRPJ', 'irpj', '#1f2a5a'), ('CSLL', 'csll', '#0ea472'), ('COFINS', 'cofins', '#e8632b'),
                       ('PIS/Pasep', 'pis_pasep', '#9aa3c0'), ('CBS', 'cbs', '#c0392b'), ('INSS/CPP', 'inss_cpp', '#3a7bd5'),
                       ('ICMS', 'icms', '#d4711a'), ('IBS', 'ibs', '#16a085'), ('IPI', 'ipi', '#7c3aed'), ('ISS', 'iss', '#e0a92e')]
    segs_das = [(l, tot.get(k, 0.0), c) for l, k, c in labels_tributo if tot.get(k, 0.0) > 0.005]
    arcs_das = _donut(segs_das, cx=100, cy=100, r=76, sw=30) if segs_das else ''
    tot_das = sum(v for _, v, _ in segs_das) or 1
    # Alíquota de cada tributo = valor do tributo ÷ receita bruta do mês (RPA). A soma das alíquotas dá a carga
    # efetiva do DAS sobre o faturamento do mês (já considerando ST, monofásico, retenções e mais de um Anexo).
    rpa_tot = float((rec.get('rpa') or {}).get('total') or 0)
    def _aq(v):
        return f'{_brl(v / rpa_tot * 100)}%' if rpa_tot > 0 else '—'
    _td = 'padding:5px 6px;border-bottom:1px solid var(--line)'
    rows_das_tbl = ''.join(
        f'<tr><td style="{_td}"><span class="dot" style="background:{c};width:9px;height:9px;border-radius:3px;display:inline-block;margin-right:7px"></span>{l}</td>'
        f'<td style="{_td};text-align:right;font-weight:700">{_aq(v)}</td>'
        f'<td style="{_td};text-align:right;color:var(--ink2)">{_brl(v/tot_das*100)}%</td><td style="{_td};text-align:right">R$ {_brl(v)}</td></tr>'
        for l, v, c in segs_das)
    if segs_das:
        rows_das_tbl += (f'<tr style="font-weight:800"><td style="padding:7px 6px">Total</td><td style="padding:7px 6px;text-align:right">{_aq(tot_das)}</td>'
                         f'<td style="padding:7px 6px;text-align:right;color:var(--ink2)">100,00%</td><td style="padding:7px 6px;text-align:right">R$ {_brl(tot_das)}</td></tr>')
    leg_das = ''.join(f'<div class="lg"><span class="dot" style="background:{c}"></span>{l}<b>{f"{v/tot_das*100:.1f}".replace(".", ",")}%</b></div>' for l, v, c in segs_das)

    limite = 4_800_000.0
    pct_limite = min(rec['rbt12']['total'] / limite * 100, 100) if limite else 0
    falta_limite = max(limite - rec['rbt12']['total'], 0)

    # Composição por atividade — só quando há mais de um bloco de atividade no
    # período (ex.: Comércio + Serviços misturados, ou mesmo Anexo com/sem
    # retenção de ISS). Cada atividade usa SEU PRÓPRIO Anexo e tributos.
    ativ_cards = ''
    if len(atividades) > 1:
        for i, a in enumerate(atividades):
            segs_a = [(l, a['tributos'].get(k, 0.0), c) for l, k, c in labels_tributo if a['tributos'].get(k, 0.0) > 0.005]
            tot_a = sum(v for _, v, _ in segs_a) or 1
            arcs_a = _donut(segs_a, cx=64, cy=64, r=48, sw=20) if segs_a else ''
            leg_a = ''.join(f'<div class="lg" style="font-size:11.5px;padding:3px 0"><span class="dot" style="background:{c}"></span>{l}<b>{v/tot_a*100:.1f}%</b></div>' for l, v, c in segs_a)
            aliq_a = a['aliquota_oficial']['aliquota_efetiva'] if a.get('aliquota_oficial') else None
            anexo_a = f"Anexo {a['anexo']}" if a['anexo'] else 'Anexo não identificado'
            ativ_cards += f'''<div class="card sec" style="animation-delay:{0.22 + i*0.05:.2f}s">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:14px;flex-wrap:wrap">
          <div><h3 style="margin:0"><span class="dot"></span>Atividade {i+1}</h3>
            <div style="font-size:12px;color:var(--ink2);margin-top:4px;max-width:520px">{_esc(a["descricao"])}</div></div>
          <div style="text-align:right">
            <span class="tagint" style="background:#eef1f7;color:var(--navy)">{_esc(anexo_a)}</span>
            <div style="font-size:11px;color:var(--ink2);margin-top:4px">Receita: R$ {_brl(a["receita_bruta_informada"])}{f" · Alíquota efetiva {_brl(aliq_a)}%" if aliq_a is not None else ""}</div>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:16px">
          <svg width="128" height="128" viewBox="0 0 128 128"><circle cx="64" cy="64" r="48" fill="none" stroke="#eef1f7" stroke-width="20"/>{arcs_a}</svg>
          <div style="flex:1">{leg_a}</div>
        </div>
      </div>'''

    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Painel do Simples Nacional · {_esc(contrib['nome_empresarial'])}</title>
<style>{_CSS}
@keyframes growup{{from{{height:0}}}}
.sn-track{{background:#eef0f7;border-radius:999px;height:26px;overflow:hidden;margin-top:10px}}
.sn-fill{{background:linear-gradient(90deg,#0ea472,#3ddb9e);height:100%;border-radius:999px;width:0%}}
.sn-scale{{display:flex;justify-content:space-between;font-size:11px;color:var(--ink2);margin-top:6px}}
.sn-insight{{background:#fff7ed;border-left:4px solid var(--orange);padding:12px 16px;border-radius:8px;font-size:12.5px;color:#7a4a1f;margin-bottom:16px}}
.sn-chartbox{{position:relative;height:240px;margin:20px 10px 26px}}
</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>Liddera | Inteligência em Negócios</b><div>Painel do Simples Nacional</div></div>
  </header>
  <div class="band sec" style="animation-delay:.05s;justify-content:space-between">
    <div><h1>{_esc(contrib['nome_empresarial'])}</h1>
      <div class="meta">CNPJ {_esc(estab['cnpj'])} · Competência {_esc(apur['pa'])}</div>
      <span class="tagint" style="background:#e8632b;color:#fff;font-weight:800;border-color:transparent;margin-top:8px;display:inline-block">Anexo {_esc(anexo_txt)} · {faixa_txt}</span></div>
    <div style="text-align:right">
      <div style="font-size:38px;font-weight:800;line-height:1">{_brl(aliq_efetiva)}<span style="font-size:17px">%</span></div>
      {delta_html}
      <div style="font-size:10.5px;color:#c7cbe8;text-transform:uppercase;letter-spacing:.4px;margin-top:2px">Alíquota efetiva{' (atividade principal)' if len(atividades) > 1 else ''}</div>
    </div>
  </div>

  <div class="kpis sec" style="animation-delay:.1s;grid-template-columns:repeat(4,1fr)">
    <div class="kpi"><div class="l">Faturamento (RBT12)</div><div class="v">R$ {_brl(rec['rbt12']['total'])}</div></div>
    <div class="kpi"><div class="l">Faturamento do mês</div><div class="v">R$ {_brl(rec['rpa']['total'])}</div></div>
    <div class="kpi big"><div class="l">DAS do mês</div><div class="v">R$ {_brl(das['total'])}</div></div>
    <div class="kpi"><div class="l">Faixa de enquadramento</div><div class="v">{faixa_txt}</div></div>
  </div>

  {'' if len(ultimos12) < 2 else f'''<div class="card sec" style="animation-delay:.15s">
    <h3><span class="dot"></span>Evolução do faturamento — últimos {len(ultimos12)} meses</h3>
    <div class="sn-chartbox"><div style="position:relative;width:{total_w}px;height:100%;margin:0 auto">{bars}</div></div>
  </div>'''}

  <div class="card sec" style="animation-delay:.2s;display:grid;grid-template-columns:1fr 1.3fr;gap:20px">
    <div><h3><span class="dot"></span>Composição do DAS{' — total da empresa' if len(atividades) > 1 else ''}</h3>
      <div style="display:flex;align-items:center;gap:18px">
        <svg width="190" height="190" viewBox="0 0 200 200"><circle cx="100" cy="100" r="76" fill="none" stroke="#eef1f7" stroke-width="30"/>{arcs_das}</svg>
        <div>{leg_das}</div>
      </div>
    </div>
    <div><h3><span class="dot"></span>Detalhamento do DAS — R$ {_brl(tot_das)}</h3>
      <table style="width:100%;border-collapse:collapse;font-size:13px">
        <thead><tr><th style="text-align:left;color:var(--ink2);font-size:10.5px;text-transform:uppercase;border-bottom:2px solid var(--line);padding:6px">Imposto</th>
        <th style="text-align:right;color:var(--ink2);font-size:10.5px;text-transform:uppercase;border-bottom:2px solid var(--line);padding:6px" title="Valor do tributo ÷ faturamento do mês">Alíquota</th>
        <th style="text-align:right;color:var(--ink2);font-size:10.5px;text-transform:uppercase;border-bottom:2px solid var(--line);padding:6px" title="Participação no valor do DAS">% do DAS</th>
        <th style="text-align:right;color:var(--ink2);font-size:10.5px;text-transform:uppercase;border-bottom:2px solid var(--line);padding:6px">Valor</th></tr></thead>
        <tbody style="color:var(--navy)">{rows_das_tbl}</tbody>
      </table>
      <div style="font-size:10.5px;color:var(--ink2);margin-top:8px">Alíquota = valor de cada tributo ÷ faturamento do mês (R$ {_brl(rpa_tot)}).</div>
    </div>
  </div>

  {ativ_cards}

  <div class="card sec" style="animation-delay:.3s">
    <h3><span class="dot"></span>Proximidade do limite do Simples Nacional</h3>
    <div style="font-size:13px;color:var(--ink2)">R$ {_brl(rec['rbt12']['total'])} de R$ {_brl(limite)} (teto anual)</div>
    <div class="sn-track"><div class="sn-fill" id="snFill"></div></div>
    <div class="sn-scale"><span>0</span><span>R$ 1,2M</span><span>R$ 2,4M</span><span>R$ 3,6M (sublimite)</span><span>R$ 4,8M</span></div>
    <div style="margin-top:14px;font-size:12px;color:var(--ink2)">Faltam R$ {_brl(falta_limite)} pra atingir o teto{' — ainda dentro da faixa segura.' if pct_limite < 75 else '.'}</div>
  </div>

  <footer style="text-align:center;color:var(--ink2);font-size:11px;margin-top:16px">Liddera | Inteligência em Negócios Ltda</footer>
</div>{_COUNT_JS}
<script>
requestAnimationFrame(function(){{
  var f = document.getElementById('snFill');
  if (f) {{ f.style.transition = 'width 1.2s cubic-bezier(.22,1,.36,1)'; f.style.width = '{pct_limite:.1f}%'; }}
}});
</script>
</body></html>"""


_CST_C191_PERMITIDO = {'00', '10', '20', '51', '70', '90'}
# Lista de CEST conhecidos como inválidos (fora da Tabela CEST oficial) — cresce
# conforme o Rafael for repassando mais casos encontrados na validação.
_CEST_INVALIDOS_CONHECIDOS = {'1705500', '0000000', '2007910'}
_MAPA_COD_NAT_POR_CFOP = {
    '1102': '100', '2102': '100',
    '1403': '103', '2403': '103',
    '1556': '7005', '2556': '7005', '1407': '7005', '2407': '7005',
    '1653': '121', '2653': '121',
}
# Mapeamento alternativo — só usado quando a empresa JÁ TEM esse código de
# Natureza cadastrado no 0400 dela (o que o Rafael chama de "Acumuladores").
# Se não tiver cadastrado, cai pro mapeamento padrão acima (mesmo CFOP, quando
# existir ali). 1101/2101 é novo, não tinha entrada no mapeamento padrão.
_MAPA_COD_NAT_ACUMULADOR = {
    '1102': '6000', '2102': '6000',
    '1403': '6001', '2403': '6001',
    '1101': '6002', '2101': '6002',
}
_COD_NAT_NOVOS = {'7005': 'MATERIAL DE USO E CONSUMO'}


# Cada bloco do SPED EFD ICMS/IPI tem abertura (X001) e fechamento (X990) — o
# fechamento carrega SEU PRÓPRIO contador de linhas (QTD_LIN_X), contando do
# X001 até o X990 INCLUSIVE. É inteiramente separado do Bloco 9 (9900/9999, que
# conta o ARQUIVO TODO). O Bloco 9 tem essa mesma lógica pro PRÓPRIO fechamento
# (9990, contando do 9001 ao 9990) — por isso está na lista também.
_BLOCOS_FECHAMENTO = [
    ('0000', '0990', None),  # Bloco 0 conta a partir do 0000 (abertura do ARQUIVO, que também
                              # é onde o bloco 0 começa de fato) — não do 0001, que é só o
                              # indicador de movimento do bloco. Achado real, confirmado contra
                              # o relatório de erro (esperado 1176, eu calculava 1175 usando 0001).
    ('B001', 'B990', None), ('C001', 'C990', None), ('D001', 'D990', None),
    ('E001', 'E990', None), ('G001', 'G990', None), ('H001', 'H990', None), ('K001', 'K990', None),
    ('1001', '1990', None),
    ('9001', '9990', '9999'),  # CASO ESPECIAL: o 9990 conta até o 9999 (fechamento do
                                # ARQUIVO todo) inclusive, não até ele mesmo como todo
                                # resto — achado real, confirmado contra 2 arquivos ORIGINAIS
                                # diferentes (os dois batiam exato contando até o 9999, e
                                # ficavam sistematicamente 1 a menos contando só até o 9990).
]

def _recalcula_fechamentos_bloco(linhas):
    """Recalcula o campo de contagem (2º campo) de cada registro de fechamento
    de bloco (C990, E990, 9990 etc.), contando de verdade quantas linhas existem
    entre a abertura do bloco e o limite de contagem daquele bloco (normalmente
    o próprio fechamento, mas o Bloco 9 é exceção — ver acima) — necessário
    depois de qualquer remoção/inserção de linha DENTRO de um bloco (não é
    coberto pelo recálculo do Bloco 9 global, que só conta o total do arquivo)."""
    idx_por_reg = {}
    for i, l in enumerate(linhas):
        campos = l.split('|')
        if len(campos) > 1 and campos[1]:
            idx_por_reg.setdefault(campos[1], []).append(i)
    saida = list(linhas)
    for reg_abre, reg_fecha, reg_conta_ate in _BLOCOS_FECHAMENTO:
        idx_abre = idx_por_reg.get(reg_abre)
        idx_fecha = idx_por_reg.get(reg_fecha)
        idx_limite = idx_por_reg.get(reg_conta_ate or reg_fecha)
        if not idx_abre or not idx_fecha or not idx_limite:
            continue
        i_abre, i_fecha, i_limite = idx_abre[0], idx_fecha[0], idx_limite[0]
        if i_limite < i_abre:
            continue
        qtd = i_limite - i_abre + 1
        campos_fecha = saida[i_fecha].split('|')
        if len(campos_fecha) > 2:
            campos_fecha[2] = str(qtd)
            saida[i_fecha] = '|'.join(campos_fecha)
    return saida


def _recalcula_bloco9_global(linhas):
    """Reconstrói o Bloco 9 inteiro (9900 por tipo de registro + 9990 fechamento
    do próprio bloco + 9999 total do arquivo) — extraído de `corrigir_sped_fiscal`
    pra reaproveitar também na inserção de notas faltantes (mesma necessidade:
    qualquer inserção/remoção de linha exige recontar tudo isso do zero)."""
    linhas_sem_bloco9 = [l for l in linhas if not (l.startswith('|9900|') or l.startswith('|9999|') or l.startswith('|9990|'))]
    contagem = {}
    ordem = []
    for l in linhas_sem_bloco9:
        campos = l.split('|')
        if len(campos) > 1 and campos[1]:
            reg = campos[1]
            if reg not in contagem:
                ordem.append(reg)
            contagem[reg] = contagem.get(reg, 0) + 1

    linhas_9900 = [f'|9900|{r}|{contagem[r]}|' for r in ordem]
    linhas_9900.append('|9900|9999|1|')
    linhas_9900.append('|9900|9990|1|')
    qtd_9900_total = len(linhas_9900) + 1
    linhas_9900.append(f'|9900|9900|{qtd_9900_total}|')

    total_linhas_final = len(linhas_sem_bloco9) + len(linhas_9900) + 2
    linha_9999 = f'|9999|{total_linhas_final}|'
    return linhas_sem_bloco9 + linhas_9900 + ['|9990|0|'] + [linha_9999]


_C100_C190 = ((21, 6, 'VL_BC_ICMS'), (22, 7, 'VL_ICMS'), (23, 8, 'VL_BC_ICMS_ST'), (24, 9, 'VL_ICMS_ST'), (25, 11, 'VL_IPI'))


def _acerta_vl_merc_e_chave(linhas, resumo):
    """Erros do PVA no C100 (Guia Prático da EFD ICMS/IPI), alterando linhas no lugar:
    • "O valor das mercadorias (VL_MERC do C100) deve ser maior ou igual à soma dos valores dos itens dos C170
      (exclusive para NF-e de entrada regular ou extemporânea)": o Domínio às vezes grava no VL_ITEM o valor com ST/IPI;
      o VL_MERC passa a ser a soma dos VL_ITEM da nota (o valor do documento e os C190 não mudam).
    • "O CNPJ/CPF da chave do documento eletrônico não confere com o CNPJ/CPF do participante informado": regra do
      escritório (Rafael) — nota de terceiros regular ou extemporânea (COD_SIT 00/01) passa para COD_SIT 08 (documento
      emitido com base em regime especial ou norma específica)."""
    import difal_ro as dr
    from decimal import Decimal
    resumo.setdefault('vl_merc_corrigidos', 0)
    resumo.setdefault('vl_merc_detalhe', [])
    resumo.setdefault('cod_sit_08', 0)
    resumo.setdefault('cod_sit_08_detalhe', [])
    part = {}
    for l in linhas:
        if l.startswith('|0150|'):
            c = l.split('|')
            if len(c) > 6:
                part[c[2]] = (re.sub(r'\D', '', c[5] or ''), re.sub(r'\D', '', c[6] or ''), c[3])
    cur, soma = None, Decimal('0')

    def fecha():
        if cur is None:
            return
        c = linhas[cur].split('|')
        if len(c) <= 16 or c[2] != '0' or c[5] != '55' or c[6] not in ('00', '01') or soma <= 0:
            return
        merc = Decimal(str(dr._n(c[16])))
        if merc < soma - Decimal('0.005'):
            resumo['vl_merc_corrigidos'] += 1
            if len(resumo['vl_merc_detalhe']) < 40:
                resumo['vl_merc_detalhe'].append(f'NF {c[8]}: valor das mercadorias {c[16] or "0,00"} → {dr._f(soma)} (soma dos itens)')
            c[16] = dr._f(soma)
            linhas[cur] = '|'.join(c)

    for i, l in enumerate(linhas):
        r = l[1:5] if l.startswith('|') else ''
        if r == 'C100':
            fecha()
            cur, soma = i, Decimal('0')
            c = l.split('|')
            chave = re.sub(r'\D', '', c[9] if len(c) > 9 else '')
            if len(c) > 9 and c[3] == '1' and c[5] in ('55', '65') and c[6] in ('00', '01') and len(chave) == 44 and c[4] in part:
                cnpj, cpf, nome = part[c[4]]
                doc_chave = chave[6:20]
                bate = (cnpj and doc_chave == cnpj.zfill(14)) or (cpf and doc_chave[-11:] == cpf.zfill(11) and doc_chave.startswith('000'))
                if (cnpj or cpf) and not bate:
                    antes = c[6]
                    c[6] = '08'
                    linhas[i] = '|'.join(c)
                    resumo['cod_sit_08'] += 1
                    if len(resumo['cod_sit_08_detalhe']) < 40:
                        resumo['cod_sit_08_detalhe'].append(f'NF {c[8]} ({nome}): CNPJ da chave {doc_chave} ≠ participante {cnpj or cpf}; situação {antes} → 08')
        elif r == 'C170' and cur is not None:
            c = l.split('|')
            if len(c) > 7:
                soma += Decimal(str(dr._n(c[7])))
        elif r and not r.startswith('C1') and r != 'C190':
            fecha()
            cur = None
    fecha()


def _acerta_c100_e110(linhas, resumo):
    """Erros do PVA corrigidos aqui (Guia Prático da EFD ICMS/IPI):
    • C100: VL_BC_ICMS, VL_ICMS, VL_BC_ICMS_ST, VL_ICMS_ST e VL_IPI devem ser iguais à soma dos C190 da nota. O C190
      é o resumo dos itens (C170) e é o que o PVA usa como referência; o Domínio às vezes grava no C100 outro total.
    • E110, campo 06 (VL_TOT_CREDITOS): soma do VL_ICMS dos C190, C590, D190, D590 e D730 com CFOP iniciado por 1
      (exceto 1605), 2 ou 3, e CFOP 5605. Quando muda, o E110 é recalculado (saldo, ICMS a recolher, saldo credor) e a
      guia 000 do E116 é ajustada. Altera linhas no lugar (não insere nem remove)."""
    from decimal import Decimal
    import difal_ro as dr
    resumo.setdefault('c100_totais_corrigidos', 0)
    resumo.setdefault('c100_totais_detalhe', [])
    resumo.setdefault('avisos_c100_e110', [])
    cur, somas, nota = None, None, None

    def fecha():
        if cur is None or somas is None:
            return
        c = linhas[cur].split('|')
        if len(c) <= 25 or c[6] in ('02', '03', '04', '05'):
            return
        mudou = []
        for i_c100, i_c190, nome in _C100_C190:
            alvo = somas[i_c190]
            if abs(Decimal(str(dr._n(c[i_c100]))) - alvo) >= Decimal('0.005'):
                mudou.append(f'{nome} {c[i_c100] or "0,00"} → {dr._f(alvo)}')
                c[i_c100] = dr._f(alvo)
        if mudou:
            linhas[cur] = '|'.join(c)
            resumo['c100_totais_corrigidos'] += 1
            if len(resumo['c100_totais_detalhe']) < 40:
                resumo['c100_totais_detalhe'].append(f'NF {c[8]} ({"entrada" if c[2] == "0" else "saída"}): ' + '; '.join(mudou))
    for i, l in enumerate(linhas):
        c = l.split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r == 'C100':
            fecha()
            cur, somas = i, None
        elif cur is not None and r in dr.FILHOS_C100:
            if r == 'C190' and len(c) > 11:
                somas = somas or {j: Decimal('0') for j in (6, 7, 8, 9, 11)}
                for j in (6, 7, 8, 9, 11):
                    somas[j] += Decimal(str(dr._n(c[j])))
        else:
            fecha()
            cur, somas = None, None
    fecha()

    # E110, campo 06
    soma, i110, cab = Decimal('0'), None, {}
    for i, l in enumerate(linhas):
        c = l.split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r == '0000' and len(c) > 9:
            cab = {'dt_ini': c[4], 'uf': c[9]}
        elif r in ('C190', 'C590', 'D190', 'D590', 'D730') and len(c) > 7:
            cf = c[3]
            if (cf[:1] in '123' and cf != '1605') or cf == '5605':
                soma += Decimal(str(dr._n(c[7])))
        elif r == 'E110' and len(c) > 15:
            i110 = i
    if i110 is None:
        return
    c = linhas[i110].split('|')
    atual = Decimal(str(dr._n(c[6])))
    delta = soma - atual
    if abs(delta) < Decimal('0.005'):
        return
    r2 = {'avisos': []}
    novas, erro = dr.aplica_apuracao(linhas, {'i': i110, 'c': c}, {6: float(delta)}, {}, cab, set(), r2)
    if erro or novas:
        linhas[i110] = '|'.join(c)          # aplica_apuracao já mexeu: desfaz e avisa
        resumo['avisos_c100_e110'].append(f'O campo 06 do E110 (R$ {dr._f(atual)}) não fecha com a soma dos créditos das notas (R$ {dr._f(soma)}), '
                                          'mas a correção faria a empresa passar a ter ICMS a recolher sem guia (E116): corrija à mão.')
        return
    resumo['e110_creditos'] = {'antes': float(atual), 'depois': float(soma), 'diferenca': float(delta),
                               'recolher_antes': r2['e110_antes']['recolher'], 'recolher_depois': r2['e110_depois']['recolher'],
                               'credor_antes': r2['e110_antes']['sld_transp'], 'credor_depois': r2['e110_depois']['sld_transp'],
                               'e116': r2.get('e116', '')}
    resumo['avisos_c100_e110'].extend(r2.get('avisos') or [])


def gtin_valido(g):
    """GTIN-8/12/13/14 com dígito verificador certo (módulo 10 da GS1, pesos 3 e 1 da direita para a esquerda)."""
    g = str(g or '').strip()
    if not g.isdigit() or len(g) not in (8, 12, 13, 14) or not g.strip('0'):
        return False
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(g[:-1])))
    return (10 - soma % 10) % 10 == int(g[-1])


def corrigir_sped_fiscal(texto, cest_invalidos=None):
    """Corrige erros de validação comuns do SPED Fiscal (EFD ICMS/IPI) — MÓDULO
    RESTRITO AO ADMIN, altera o arquivo que será reenviado ao governo:
    1) Remove C191 cujo C190 pai tem CST fora de {00,10,20,51,70,90} (regra
       oficial: o campo VL_FCP_OP só pode ser preenchido nesses casos);
    2) Remove o bloco E500/E510.../E520 quando a empresa não é contribuinte de IPI;
    3) Limpa COD_BARRA (campo 4) do 0200 e do 0220 quando não for um GTIN válido: "SEM GTIN", o próprio código
       interno (ex.: 00027037), número inventado ou dígito verificador errado. O campo só aceita GTIN-8, GTIN-12,
       GTIN-13 ou GTIN-14 com dígito verificador certo e é preenchido "se houver" (Guia Prático da EFD ICMS/IPI,
       registro 0200, campo 04) — o PVA acusa "Código de barras inválido". Sem GTIN válido, o campo fica vazio;
    4) Limpa CEST (campo 13) do 0200 quando estiver na lista de CEST inválidos
       informada (lista que cresce conforme repassado pelo usuário — não há
       como validar contra a Tabela CEST oficial completa sem ela);
    5) Corrige COD_NAT (campo 12) do C170 quando for "0", baseado no CFOP
       (campo 11) — mapa por enquanto: 1102/2102→100, 1403/2403→103,
       1556/2556→106, 1653/2653→121. Cria o registro 0400 correspondente
       (só os que faltarem) se ainda não existir no arquivo.
    Recalcula o Bloco 9 (9900 por tipo de registro + 9999 total de linhas) no
    final — testado e validado linha a linha contra um SPED real: todas as
    contagens batem exatamente, e nenhuma linha fora do escopo é alterada.
    Devolve (texto_corrigido, resumo)."""
    cest_invalidos = _CEST_INVALIDOS_CONHECIDOS | set(cest_invalidos or [])
    quebra = '\r\n' if '\r\n' in texto else '\n'
    linhas = texto.split(quebra)
    tinha_linha_final_vazia = bool(linhas) and linhas[-1] == ''
    if tinha_linha_final_vazia:
        linhas = linhas[:-1]

    resumo = {
        'c191_removidos': 0, 'e500_linhas_removidas': 0,
        'gtin_limpos': 0, 'cest_limpos': 0, 'cod_nat_corrigidos': 0,
        'registro_0400_criado': [],
    }

    # 1) índices de C191 inválidos (olhando o CST do C190 logo anterior)
    indices_remover = set()
    ultimo_cst_c190 = None
    for i, l in enumerate(linhas):
        campos = l.split('|')
        if len(campos) < 2:
            continue
        reg = campos[1]
        if reg == 'C190':
            ultimo_cst_c190 = campos[2] if len(campos) > 2 else ''
        elif reg == 'C191':
            cst2 = (ultimo_cst_c190 or '')[-2:]
            if cst2 not in _CST_C191_PERMITIDO:
                indices_remover.add(i)
                resumo['c191_removidos'] += 1

    # 2) bloco E500...E520 inteiro
    i = 0
    while i < len(linhas):
        campos = linhas[i].split('|')
        if len(campos) > 1 and campos[1] == 'E500':
            j = i
            while j < len(linhas):
                c2 = linhas[j].split('|')
                if j not in indices_remover:
                    resumo['e500_linhas_removidas'] += 1
                indices_remover.add(j)
                if len(c2) > 1 and c2[1] == 'E520':
                    break
                j += 1
            i = j + 1
        else:
            i += 1

    # 3+4+5) edita campos em 0200 e C170, remove linhas marcadas
    codigos_0400_existentes = {
        l.split('|')[2] for l in linhas
        if l.startswith('|0400|') and len(l.split('|')) > 2
    }
    codigos_novos_usados = set()
    novas_linhas = []
    for i, l in enumerate(linhas):
        if i in indices_remover:
            continue
        campos = l.split('|')
        if len(campos) < 2:
            novas_linhas.append(l)
            continue
        reg = campos[1]
        alterado = False
        if reg == '0220' and len(campos) > 4 and campos[4].strip() and not gtin_valido(campos[4]):
            campos[4] = ''
            resumo['gtin_limpos'] += 1
            alterado = True
        if reg == '0200' and len(campos) > 13:
            if campos[4].strip() and not gtin_valido(campos[4]):
                campos[4] = ''
                resumo['gtin_limpos'] += 1
                alterado = True
            if campos[13] in cest_invalidos:
                campos[13] = ''
                resumo['cest_limpos'] += 1
                alterado = True
        elif reg == 'C170' and len(campos) > 12:
            if campos[12] == '0':
                cfop = campos[11] if len(campos) > 11 else ''
                cod_acumulador = _MAPA_COD_NAT_ACUMULADOR.get(cfop)
                if cod_acumulador and cod_acumulador in codigos_0400_existentes:
                    novo_cod = cod_acumulador
                else:
                    novo_cod = _MAPA_COD_NAT_POR_CFOP.get(cfop)
                if novo_cod:
                    campos[12] = novo_cod
                    codigos_novos_usados.add(novo_cod)
                    resumo['cod_nat_corrigidos'] += 1
                    alterado = True
        if alterado:
            l = '|'.join(campos)
        novas_linhas.append(l)
    linhas = novas_linhas

    # cria no 0400 só os códigos que FORAM DE FATO usados na correção e ainda não existiam
    codigos_a_criar = sorted(codigos_novos_usados - codigos_0400_existentes)
    if codigos_a_criar:
        pos_insercao = None
        for i, l in enumerate(linhas):
            campos = l.split('|')
            if len(campos) > 1 and campos[1] == '0400':
                pos_insercao = i + 1
        if pos_insercao is None:
            for i, l in enumerate(linhas):
                campos = l.split('|')
                if len(campos) > 1 and campos[1] == '0000':
                    pos_insercao = i + 1
                    break
        if pos_insercao is not None:
            for cod in codigos_a_criar:
                desc = _COD_NAT_NOVOS.get(cod, f'NATUREZA {cod}')
                linhas.insert(pos_insercao, f'|0400|{cod}|{desc}|')
                pos_insercao += 1
                resumo['registro_0400_criado'].append(cod)

    # 6) e 7) totais do C100 iguais à soma do C190 e campo 06 do E110 igual à soma oficial dos créditos
    _acerta_c100_e110(linhas, resumo)
    # 8) VL_MERC menor que a soma dos itens e 9) CNPJ da chave diferente do participante (→ COD_SIT 08)
    _acerta_vl_merc_e_chave(linhas, resumo)

    # recalcula bloco 9 (9900 por tipo + 9999 total de linhas do arquivo) —
    # ver `_recalcula_bloco9_global` (extraída daqui, reaproveitada também na
    # inserção de notas faltantes). Achado real preservado nela: 9990 fica
    # ANTES das linhas 9900 se não reposicionar — quebra a ordem que o
    # validador exige.
    linhas_finais = _recalcula_bloco9_global(linhas)

    # Cada bloco (C, E, e qualquer outro) tem seu PRÓPRIO contador de linhas no
    # registro de fechamento (ex.: C990 tem QTD_LIN_C, contando do C001 ao C990
    # inclusive) — é SEPARADO do Bloco 9 acima. Removi/inseri linha dentro de
    # blocos (C191 do bloco C, E500/E510/E520 do bloco E, e possivelmente um 0400
    # novo no bloco 0) sem atualizar esse contador próprio — achado real, confirmado
    # contra o relatório de erro do usuário (bateu exato: C990 errado em +1204,
    # E990 errado em +13 — exatamente a quantidade removida de cada bloco).
    linhas_finais = _recalcula_fechamentos_bloco(linhas_finais)

    if tinha_linha_final_vazia:
        linhas_finais.append('')
    texto_corrigido = quebra.join(linhas_finais)
    resumo['total_linhas_final'] = len(linhas_finais)
    return texto_corrigido, resumo


def gerar_visualizacao_sped_html(texto, nome_empresa='', periodo=''):
    """Visualização completa de TODOS os registros de um SPED Fiscal — agrupados
    por tipo (aba com contagem), tabela paginada (renderiza só a página atual via
    JS — testado contra um SPED real com 20 mil linhas num único tipo; renderizar
    tudo de uma vez travava o navegador por 8+ segundos) e com busca por texto.
    Usado no módulo de Correção do SPED (Admin), pra conferir o arquivo inteiro
    antes e depois de corrigir."""
    quebra = '\r\n' if '\r\n' in texto else '\n'
    linhas = [l for l in texto.split(quebra) if l.strip()]

    por_tipo = {}
    ordem_tipos = []
    for l in linhas:
        campos = l.split('|')
        if len(campos) < 2:
            continue
        tipo = campos[1]
        corpo = campos[2:-1] if campos and campos[-1] == '' else campos[2:]
        if tipo not in por_tipo:
            por_tipo[tipo] = []
            ordem_tipos.append(tipo)
        por_tipo[tipo].append(corpo)

    logo = _logo_uri()
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''

    botoes = ''.join(
        f'<button class="sptab{" on" if i == 0 else ""}" data-tipo="{_esc(t)}" onclick="mostrarTipo(\'{_esc(t)}\')">{_esc(t)} <span class="cnt">{len(por_tipo[t])}</span></button>'
        for i, t in enumerate(ordem_tipos)
    )

    # dados como JSON (bem mais compacto que <tr><td> repetido) — a tabela é
    # montada e paginada via JS, só a pagina atual vira DOM de verdade.
    dados_json = json.dumps(por_tipo, ensure_ascii=False)
    primeiro_tipo = ordem_tipos[0] if ordem_tipos else ''

    total_registros = len(linhas)
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Todos os dados do SPED · {_esc(nome_empresa)}</title>
<style>{_CSS}
.sptabs{{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px}}
.sptab{{background:#eef1f7;border:none;border-radius:8px;padding:7px 12px;font-size:12px;font-weight:700;color:var(--navy);cursor:pointer}}
.sptab.on{{background:var(--navy);color:#fff}}
.sptab .cnt{{opacity:.7;font-weight:600;margin-left:3px}}
.spsearch{{width:100%;border:1px solid var(--line);border-radius:10px;padding:11px 14px;font-size:13.5px;margin-bottom:14px}}
.sptable-wrap{{overflow:auto;border:1px solid var(--line);border-radius:10px}}
table.sptable{{width:100%;border-collapse:collapse;font-size:11.5px;white-space:nowrap}}
table.sptable th{{position:sticky;top:0;background:#f7f8fc;text-align:left;padding:7px 10px;color:var(--ink2);font-size:10px;text-transform:uppercase;border-bottom:2px solid var(--line)}}
table.sptable td{{padding:6px 10px;border-top:1px solid #f3f4f9;color:var(--navy)}}
.sppag{{display:flex;align-items:center;gap:10px;justify-content:center;padding:12px;font-size:12.5px;color:var(--ink2)}}
.sppag button{{background:#eef1f7;border:none;border-radius:7px;padding:6px 12px;font-size:12px;font-weight:700;color:var(--navy);cursor:pointer}}
.sppag button:disabled{{opacity:.35;cursor:default}}
</style></head><body><div class="wrap">
  <header class="sec">{logo_html}
    <div class="h-txt"><b>FiscoCont+ · Módulo Admin</b><div>Todos os dados do SPED Fiscal</div></div>
    <span class="tagint" style="background:#e23d4c;color:#fff;border-color:transparent">acesso restrito</span></header>
  <div class="band sec" style="animation-delay:.05s"><div>
    <h1>{_esc(nome_empresa)}</h1>
    <div class="meta">Competência {_esc(periodo)} · {total_registros:,} registro(s) no total</div>
  </div></div>
  <input class="spsearch" id="spBusca" type="text" placeholder="Buscar dentro da tabela do tipo atual…" oninput="buscar()">
  <div class="sptabs">{botoes}</div>
  <div class="sptable-wrap"><table class="sptable"><thead><tr id="spHead"></tr></thead><tbody id="spBody"></tbody></table></div>
  <div class="sppag">
    <button id="spPrev" onclick="mudarPagina(-1)">‹ Anterior</button>
    <span id="spInfo"></span>
    <button id="spNext" onclick="mudarPagina(1)">Próxima ›</button>
  </div>
</div>
<script>
var DADOS = {dados_json};
var TIPO_ATUAL = '{primeiro_tipo}';
var FILTRADOS = DADOS[TIPO_ATUAL] || [];
var PAGINA = 0;
var POR_PAGINA = 100;

function mostrarTipo(tipo) {{
  TIPO_ATUAL = tipo;
  PAGINA = 0;
  document.querySelectorAll('.sptab').forEach(function(b) {{ b.classList.toggle('on', b.dataset.tipo === tipo); }});
  document.getElementById('spBusca').value = '';
  buscar();
}}
function buscar() {{
  var termo = document.getElementById('spBusca').value.toLowerCase();
  var base = DADOS[TIPO_ATUAL] || [];
  FILTRADOS = termo ? base.filter(function(linha) {{ return linha.join('|').toLowerCase().indexOf(termo) !== -1; }}) : base;
  PAGINA = 0;
  render();
}}
function mudarPagina(delta) {{
  PAGINA = Math.max(0, Math.min(PAGINA + delta, Math.ceil(FILTRADOS.length / POR_PAGINA) - 1));
  render();
}}
function render() {{
  var nCampos = 0;
  FILTRADOS.forEach(function(l) {{ if (l.length > nCampos) nCampos = l.length; }});
  var head = document.getElementById('spHead');
  head.innerHTML = '';
  for (var i = 0; i < nCampos; i++) {{
    var th = document.createElement('th'); th.textContent = 'Campo ' + (i + 1); head.appendChild(th);
  }}
  var inicio = PAGINA * POR_PAGINA;
  var pagina = FILTRADOS.slice(inicio, inicio + POR_PAGINA);
  var body = document.getElementById('spBody');
  body.innerHTML = '';
  pagina.forEach(function(linha) {{
    var tr = document.createElement('tr');
    for (var i = 0; i < nCampos; i++) {{
      var td = document.createElement('td'); td.textContent = linha[i] || ''; tr.appendChild(td);
    }}
    body.appendChild(tr);
  }});
  var totalPaginas = Math.max(1, Math.ceil(FILTRADOS.length / POR_PAGINA));
  document.getElementById('spInfo').textContent = 'Página ' + (PAGINA + 1) + ' de ' + totalPaginas + ' · ' + FILTRADOS.length + ' registro(s)';
  document.getElementById('spPrev').disabled = PAGINA === 0;
  document.getElementById('spNext').disabled = PAGINA >= totalPaginas - 1;
}}
render();
</script>
</body></html>"""


def ler_certificado_pfx(caminho, senha):
    """Lê um certificado A1 (.pfx) e devolve CNPJ, razão social e validade."""
    from cryptography.hazmat.primitives.serialization import pkcs12
    import re as _re

    with open(caminho, 'rb') as f:
        pfx_bytes = f.read()
    chave_privada, certificado, cadeia = pkcs12.load_key_and_certificates(pfx_bytes, senha.encode('utf-8'))
    if chave_privada is None or certificado is None:
        raise ValueError('Certificado sem chave privada ou sem certificado válido — senha errada ou arquivo corrompido.')

    titular = certificado.subject.rfc4514_string()
    # e-CNPJ: "NOME:14 dígitos"; e-CPF: "NOME:11 dígitos" (ICP-Brasil). Achado real (Rafael, 04/11/2026): só o CNPJ
    # era lido, o e-CPF ficava com documento vazio e o cadastro seguinte apagava o anterior (mesmo "documento" vazio).
    m = _re.search(r':(\d{14})(?!\d)', titular)
    m_cpf = None if m else _re.search(r':(\d{11})(?!\d)', titular)
    cnpj = m.group(1) if m else (m_cpf.group(1) if m_cpf else '')
    m2 = _re.search(r'CN=([^:,]+)', titular)
    razao_social = m2.group(1).strip() if m2 else titular
    return {
        'cnpj': cnpj, 'razao_social': razao_social, 'tipo_doc': 'CPF' if len(cnpj) == 11 else ('CNPJ' if cnpj else ''),
        'validade': certificado.not_valid_after_utc.strftime('%Y-%m-%d'),
        'titular_completo': titular,
    }


def testar_senhas_certificados(itens):
    """Pra cada certificado, tenta as senhas candidatas (tiradas do nome do
    arquivo etc.) até uma abrir o .pfx. Devolve só o ÍNDICE da candidata que
    funcionou (não a senha), pra ela não ir parar num arquivo de saída."""
    resultados = []
    for it in itens:
        caminho = it.get('caminho', '')
        r = {'caminho': caminho, 'ok': False}
        if not os.path.isfile(caminho):
            r['detalhe'] = 'arquivo não encontrado'
            resultados.append(r)
            continue
        ultimo = ''
        for i, senha in enumerate(it.get('candidatas') or []):
            try:
                info = ler_certificado_pfx(caminho, senha)
            except Exception as e:
                ultimo = str(e)
                continue
            r.update({'ok': True, 'indice_senha': i, 'info': info})
            break
        if not r['ok'] and ultimo:
            r['detalhe'] = ultimo[:160]
        resultados.append(r)
    return resultados


def _resumo_cert_pem(cert_pem_path):
    """Titular, autoridade emissora e validade do certificado (só o 1º do PEM) — para explicar recusas do ADN."""
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from datetime import datetime as _dt, timezone as _tz
        with open(cert_pem_path, 'rb') as f:
            c = x509.load_pem_x509_certificate(f.read())
        cn = lambda n: (n.get_attributes_for_oid(NameOID.COMMON_NAME) or [None])[0]
        tit = cn(c.subject); emi = cn(c.issuer)
        fim = getattr(c, 'not_valid_after_utc', None) or c.not_valid_after.replace(tzinfo=_tz.utc)
        venc = fim < _dt.now(_tz.utc)
        txt = (f"titular {tit.value if tit else '?'}, emitido por {emi.value if emi else '?'}, "
               f"válido até {fim.strftime('%d/%m/%Y')}" + (' (VENCIDO)' if venc else ''))
        return {'texto': txt, 'vencido': venc}
    except Exception:
        return {}


def _extrair_cert_chave_temp(caminho_pfx, senha):
    """Extrai certificado + chave privada do .pfx pra arquivos PEM temporários."""
    from cryptography.hazmat.primitives.serialization import pkcs12, Encoding, PrivateFormat, NoEncryption

    with open(caminho_pfx, 'rb') as f:
        pfx_bytes = f.read()
    chave_privada, certificado, cadeia = pkcs12.load_key_and_certificates(pfx_bytes, senha.encode('utf-8'))
    if chave_privada is None or certificado is None:
        raise ValueError('Certificado sem chave privada ou sem certificado válido — senha errada ou arquivo corrompido.')

    tmp_dir = tempfile.mkdtemp(prefix='fc_cert_')
    cert_path = os.path.join(tmp_dir, 'cert.pem')
    key_path = os.path.join(tmp_dir, 'key.pem')
    with open(cert_path, 'wb') as f:
        f.write(certificado.public_bytes(Encoding.PEM))
        for c in (cadeia or []):
            f.write(c.public_bytes(Encoding.PEM))
    with open(key_path, 'wb') as f:
        f.write(chave_privada.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    return cert_path, key_path, tmp_dir


def parse_nfse_xml(path):
    """Extrai os campos da NFS-e nacional (layout SPED/SEFIN Nacional)."""
    t = _read_text(path)
    bloco_emit = re.search(r'<emit>(.*?)</emit>', t, re.S)
    bloco_emit = bloco_emit.group(1) if bloco_emit else ''
    bloco_prest = re.search(r'<prest>(.*?)</prest>', t, re.S)
    bloco_prest = bloco_prest.group(1) if bloco_prest else ''
    bloco_toma = re.search(r'<toma>(.*?)</toma>', t, re.S)
    bloco_toma = bloco_toma.group(1) if bloco_toma else ''
    bloco_trib = re.search(r'<trib>(.*?)</trib>', t, re.S)
    bloco_trib = bloco_trib.group(1) if bloco_trib else ''

    chave_m = re.search(r'Id="NFS(\d{50})"', t)
    chave = chave_m.group(1) if chave_m else ''
    nnfse = _campo(t, 'nNFSe')
    dcompet = _campo(t, 'dCompet') or (_campo(t, 'dhProc')[:10] if _campo(t, 'dhProc') else '')
    demissao = _emissao_nfse(t) or dcompet[:10]      # sem data de emissão no XML, cai na competência para a nota não sumir

    prest_cnpj = _campo(bloco_emit, 'CNPJ') or _campo(bloco_prest, 'CNPJ')
    prest_cpf = _campo(bloco_emit, 'CPF') or _campo(bloco_prest, 'CPF')
    toma_cnpj = _campo(bloco_toma, 'CNPJ')
    toma_cpf = _campo(bloco_toma, 'CPF')
    toma_nome = _campo(bloco_toma, 'xNome')

    tp_ret_issqn = _campo(bloco_trib, 'tpRetISSQN')
    tp_ret_pis = _campo(bloco_trib, 'tpRetPisCofins')

    vserv_m = re.search(r'<vServ>([\d.]+)</vServ>', t)
    vserv = _numx(vserv_m.group(1)) if vserv_m else 0.0
    vliq_m = re.search(r'<valores><vBC>[\d.]+</vBC>.*?<vLiq>([\d.]+)</vLiq>', t, re.S)
    vliq = _numx(vliq_m.group(1)) if vliq_m else vserv
    vissqn_m = re.search(r'<vISSQN>([\d.]+)</vISSQN>', t)
    vissqn = _numx(vissqn_m.group(1)) if vissqn_m else 0.0

    v_ret_pis_cofins_csll = _numx(_campo(bloco_trib, 'vRetCSLL'))
    v_ret_irrf = _numx(_campo(bloco_trib, 'vRetIRRF'))
    v_ret_cp = _numx(_campo(bloco_trib, 'vRetCP'))
    v_pis = _numx(_campo(bloco_trib, 'vPis'))
    v_cofins = _numx(_campo(bloco_trib, 'vCofins'))
    v_total_ret = _numx(_campo(t, 'vTotalRet'))          # "Total das Retenções" que a própria Receita calculou
    v_desc = _numx(_campo(t, 'vDescIncond')) + _numx(_campo(t, 'vDescCond'))

    # Situações conforme o leiaute nacional (Anexo I + NT SE/CGNFS-e 007/2026):
    #   tpRetISSQN: 1 = Não retido · 2 = Retido pelo tomador · 3 = Retido pelo intermediário
    #   tpRetPisCofins: 0 = nenhum retido · 2 = PIS/COFINS não retidos · 1,3..9 = alguma retenção
    # achado real (Rafael, 14/10): o código 2 ("NÃO retidos") era contado como retido — a nota
    # ia para "Com retenção" sem nenhum valor ("Sem detalhamento por tributo").
    iss_marcado_retido = tp_ret_issqn in ('2', '3')
    pc_marcado_retido = tp_ret_pis in ('1', '3', '4', '5', '6', '7', '8', '9')
    obs = []          # (nivel, texto) — 'alerta' entra no quadro de inconsistências; 'info' só explica

    # PIS/COFINS/CSLL: desde a NT 007/2026 o retido vai somado em vRetCSLL. No leiaute antigo
    # (só códigos 1/2), PIS/COFINS retidos vinham em vPis/vCofins — aceita os dois.
    v_pc_ret = v_ret_pis_cofins_csll
    pc_separado = None    # (pis, cofins, csll) quando PIS/COFINS retidos vêm nos campos de débito próprio
    if (v_pis or v_cofins) and (pc_marcado_retido or v_ret_pis_cofins_csll):
        # achado real (Rafael, 14/10 — NFS-e 83451, TOTVS): PIS R$ 46,15 e COFINS R$ 213,00 em
        # vPis/vCofins, só a CSLL (R$ 71,00) em vRetCSLL, sem Total das Retenções — mas o Valor
        # Líquido desconta os três (4,65%). O emitente seguiu o leiaute antigo. Quem confirma é
        # o próprio valor: Total das Retenções ou Valor Líquido batendo com a soma dos três.
        outros = (vissqn if tp_ret_issqn in ('2', '3') else 0.0) + v_ret_irrf + v_ret_cp
        soma3 = outros + v_ret_pis_cofins_csll + v_pis + v_cofins
        bate_total = bool(v_total_ret) and abs(v_total_ret - soma3) < 0.02
        bate_liq = bool(vliq_m) and vserv > 0 and abs((vserv - v_desc - vliq) - soma3) < 0.02
        if (pc_marcado_retido and not v_pc_ret) or bate_total or bate_liq:
            v_pc_ret = round(v_ret_pis_cofins_csll + v_pis + v_cofins, 2)
            pc_separado = (v_pis, v_cofins, v_ret_pis_cofins_csll)
            confirma = ('o Valor Líquido da nota desconta exatamente esses valores' if bate_liq
                        else 'o Total das Retenções confere com esses valores' if bate_total else 'a nota está marcada como retida')
            obs.append(('info', f'PIS (R$ {_brl(v_pis)}) e COFINS (R$ {_brl(v_cofins)}) retidos vieram nos campos de "débito de apuração própria" '
                                + (f'e só a CSLL (R$ {_brl(v_ret_pis_cofins_csll)}) no campo de retidos ' if v_ret_pis_cofins_csll else '')
                                + f'— forma antiga de preencher (antes da NT 007/2026). Considerados retidos porque {confirma}. '
                                f'Total retido de PIS/COFINS/CSLL: R$ {_brl(v_pc_ret)}.'))

    # ISS retido: vale o valor do ISSQN; marcado como retido SEM valor não conta (pedido Rafael, 14/10)
    v_iss_retido = vissqn if iss_marcado_retido else 0.0

    retencoes_detalhe = []
    if v_iss_retido:
        retencoes_detalhe.append({'tributo': 'ISS', 'valor': v_iss_retido})
    if pc_separado:
        for nome, v in zip(('PIS', 'COFINS', 'CSLL'), pc_separado):
            if v:
                retencoes_detalhe.append({'tributo': nome, 'valor': round(v, 2)})
    elif v_pc_ret:
        retencoes_detalhe.append({'tributo': 'PIS/COFINS/CSLL', 'valor': v_pc_ret})
    if v_ret_irrf:
        retencoes_detalhe.append({'tributo': 'IRRF', 'valor': v_ret_irrf})
    if v_ret_cp:
        retencoes_detalhe.append({'tributo': 'INSS (Contrib. Previdenciária)', 'valor': v_ret_cp})
    total_retido = round(sum(r['valor'] for r in retencoes_detalhe), 2)
    # Regra (pedido Rafael, 14/10): o que manda é o VALOR retido no XML. Marcada como retida
    # sem nenhum valor → a nota é considerada SEM retenção, só com um aviso de atenção.
    retido = total_retido > 0

    sem_valor = []
    if iss_marcado_retido and not vissqn:
        sem_valor.append('ISS (retido ' + ('pelo tomador' if tp_ret_issqn == '2' else 'pelo intermediário') + ')')
    if pc_marcado_retido and not v_pc_ret:
        sem_valor.append('PIS/COFINS/CSLL')
    if sem_valor:
        trib = ' e '.join(sem_valor)
        if not retido:
            obs.append(('alerta', f'Atenção: a nota está marcada com {trib}, mas o XML não traz valor de retenção. '
                                  'Por isso foi considerada SEM retenção.'))
        else:
            obs.append(('alerta', f'Atenção: a nota está marcada com {trib}, mas o XML não traz o valor desse tributo. '
                                  'Ele não foi somado no total retido desta nota.'))
    if not pc_marcado_retido and v_ret_pis_cofins_csll and not pc_separado:
        obs.append(('alerta', f'Atenção: a situação da nota diz que NÃO houve retenção de PIS/COFINS/CSLL, mas tem R$ {_brl(v_ret_pis_cofins_csll)} '
                              'informado como retido (campo vRetCSLL). Foi considerado o valor informado.'))

    # Retenção "escondida": a nota está como Não retido, mas o Total das Retenções ou o
    # Valor Líquido mostram que algo foi descontado do prestador.
    if not iss_marcado_retido and vissqn:
        sobra = round(v_total_ret - total_retido, 2)
        if sobra >= 0.01 and abs(sobra - vissqn) < 0.02:
            obs.append(('alerta', f'Atenção: o ISS está como "Não retido", mas o Total das Retenções (R$ {_brl(v_total_ret)}) inclui exatamente o ISSQN '
                                  f'(R$ {_brl(vissqn)}) — indício de ISS retido com a situação errada.'))
    ja_apontado = any('Total das Retenções' in tx for _, tx in obs)
    if ja_apontado:
        pass
    elif not retido and v_total_ret >= 0.01:
        obs.append(('alerta', f'Atenção: a nota está como "Não retido", mas traz R$ {_brl(v_total_ret)} no Total das Retenções.'))
    elif not retido and vserv and vliq_m:
        dif = round(vserv - v_desc - vliq, 2)
        if dif >= 0.05:
            obs.append(('alerta', f'Atenção: a nota está como "Não retido", mas o Valor Líquido (R$ {_brl(vliq)}) é R$ {_brl(dif)} menor que o '
                                  'valor do serviço menos descontos — indício de retenção não marcada.'))

    # Tomador pessoa física (CPF): em regra PF não é responsável por reter nenhum desses tributos —
    # IRRF (RIR/2018 art. 714) e PIS/COFINS/CSLL (Lei 10.833/2003 art. 30) são retidos por pessoa
    # jurídica; INSS (Lei 8.212/91 art. 31) pela "empresa" contratante; ISS (LC 116/2003 art. 6º)
    # só se a lei do município atribuir a responsabilidade ao tomador PF. Pedido Rafael, 14/10.
    pf_tributos = []
    if toma_cpf and not toma_cnpj and retido:
        if iss_marcado_retido or v_iss_retido:
            pf_tributos.append('ISS')
        if pc_marcado_retido or v_pc_ret:
            pf_tributos.append('PIS/COFINS/CSLL')
        if v_ret_irrf:
            pf_tributos.append('IRRF')
        if v_ret_cp:
            pf_tributos.append('INSS')
        lista = ', '.join(pf_tributos) or 'retenção'
        obs.append(('pf', f'Atenção: tomador pessoa física (CPF) com {lista} retido. Pessoa física, em regra, não faz retenção na fonte '
                          '(IRRF e PIS/COFINS/CSLL só são retidos por pessoa jurídica; INSS pela empresa contratante; '
                          'ISS só se a lei do município obrigar o tomador PF).'))

    alertas = [txt for nivel, txt in obs if nivel == 'alerta']
    inconsistencia_piscofins = ' '.join(alertas) or None    # nome mantido por compatibilidade (agora cobre ISS também)

    return {
        'chave': chave, 'nnfse': nnfse, 'competencia': dcompet, 'emissao': demissao,
        'prestador_cnpj': prest_cnpj or prest_cpf, 'prestador_doc_tipo': 'CNPJ' if prest_cnpj else ('CPF' if prest_cpf else ''),
        'prestador_nome': _campo(bloco_emit, 'xNome') or '(não identificado)',
        'tomador_cnpj': toma_cnpj or toma_cpf, 'tomador_doc_tipo': 'CNPJ' if toma_cnpj else ('CPF' if toma_cpf else ''),
        'tomador_nome': toma_nome or ('(pessoa física sem nome informado)' if toma_cpf else '(destinatário não identificado)'),
        'descricao': _campo(t, 'xDescServ') or _campo(t, 'xTribNac'),
        # tipo de serviço = item da lista da LC 116 (código de tributação nacional) — a NFS-e Nacional não traz CNAE
        'ctribnac': re.sub(r'\D', '', _campo(t, 'cTribNac')),
        'xtribnac': _campo(t, 'xTribNac'),
        'vserv': vserv, 'vliq': vliq, 'vissqn': vissqn,
        'retido': retido, 'tp_ret_issqn': tp_ret_issqn, 'tp_ret_pis': tp_ret_pis,
        'retencoes_detalhe': retencoes_detalhe, 'total_retido': total_retido,
        'inconsistencia_piscofins': inconsistencia_piscofins,
        'observacoes': [{'nivel': nv, 'texto': tx} for nv, tx in obs],
        'pf_com_retencao': bool(pf_tributos) or any(nv == 'pf' for nv, _ in obs),
        'pf_tributos': pf_tributos,
    }


def _participantes_nfse(xml_texto):
    """(prestador, tomador, intermediário) — CNPJ ou CPF de cada um, só dígitos."""
    def doc(tag):
        m = re.search(rf'<{tag}>(.*?)</{tag}>', xml_texto, re.S)
        if not m:
            return ''
        d = re.search(r'<(?:CNPJ|CPF)>(\d+)</(?:CNPJ|CPF)>', m.group(1))
        return d.group(1) if d else ''
    return doc('prest') or doc('emit'), doc('toma'), doc('interm')


def _destino_pdf(caminho_xml):
    """Espelha o caminho do XML dentro da pasta PDF:
    .../NFS-e/XML/Prestados/2026-08/<chave>.xml  ->  .../NFS-e/PDF/Prestados/2026-08/<chave>.pdf
    (a marca .CANCELADA no nome também é mantida)."""
    caminho_xml = os.path.abspath(caminho_xml)
    partes = caminho_xml.replace('\\', '/').split('/')
    if 'NFS-e' not in partes:
        return re.sub(r'\.xml$', '.pdf', caminho_xml, flags=re.I)
    i = len(partes) - 1 - partes[::-1].index('NFS-e')
    resto = partes[i + 1:]
    if resto and resto[0].upper() == 'XML':
        resto = resto[1:]
    resto[-1] = re.sub(r'\.xml$', '.pdf', resto[-1], flags=re.I)
    return os.path.join(os.sep.join(partes[:i + 1]) or os.sep, 'PDF', *resto)


def migrar_estrutura_nfse(pasta_nfse):
    """Estrutura antiga: NFS-e/Prestados|Tomados/AAAA-MM/x.xml. Nova: NFS-e/XML/... (e NFS-e/PDF/...).
    Move o que estiver na estrutura antiga pra dentro de XML, sem perder nada. Também remove a
    pasta _eventos_brutos (um artefato de depuração de uma versão anterior — achado real, Rafael
    28/09: confunde a equipe, não é pra ficar visível). Devolve quantos arquivos moveu."""
    diag = os.path.join(pasta_nfse, '_eventos_brutos')
    if os.path.isdir(diag):
        shutil.rmtree(diag, ignore_errors=True)
    movidos = 0
    for sub in ('Prestados', 'Tomados'):
        raiz = os.path.join(pasta_nfse, sub)
        if not os.path.isdir(raiz):
            continue
        for atual, _dirs, arquivos in os.walk(raiz):
            for nome in arquivos:
                origem = os.path.join(atual, nome)
                rel = os.path.relpath(origem, pasta_nfse)
                destino = os.path.join(pasta_nfse, 'XML', rel)
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                os.replace(origem, destino)
                movidos += 1
        for atual, _dirs, _arqs in os.walk(raiz, topdown=False):
            try:
                os.rmdir(atual)
            except OSError:
                pass
    movidos += _renomear_nsu_para_chave(pasta_nfse)
    return movidos


def _renomear_nsu_para_chave(pasta_nfse):
    """Repara arquivos salvos com o nome errado (achado real, Rafael 30/09):
    quando a Receita mandava o campo ChaveAcesso vazio, o arquivo era salvo
    como "nsu_1234.xml" em vez da chave de 50 dígitos — e o botão de PDF
    (que sempre usa a chave de dentro do XML) nunca achava esses arquivos.
    Renomeia pra chave certa, extraída do próprio conteúdo do XML."""
    corrigidos = 0
    for caminho in glob.glob(os.path.join(pasta_nfse, 'XML', '**', 'nsu_*.xml'), recursive=True):
        try:
            with open(caminho, encoding='utf-8') as f:
                m = re.search(r'Id="NFS(\d{50})"', f.read())
        except OSError:
            continue
        if not m:
            continue
        cancelada = '.CANCELADA' if caminho.upper().endswith('.CANCELADA.XML') else ''
        destino = os.path.join(os.path.dirname(caminho), f'{m.group(1)}{cancelada}.xml')
        if os.path.exists(destino):
            continue  # já existe um arquivo certo — não sobrescreve
        try:
            os.replace(caminho, destino)
            corrigidos += 1
        except OSError:
            pass
    return corrigidos


def _motivo_erro_pdf(e):
    """Explica em português o erro ao gerar o DANFSe."""
    if isinstance(e, PermissionError):
        return 'O PDF desta nota está aberto em outro programa (leitor de PDF) ou bloqueado pela sincronização do Drive. Feche o PDF e clique no botão PDF da nota para gerar de novo.'
    if isinstance(e, OSError) and len(str(getattr(e, 'filename', '') or '')) > 240:
        return 'O caminho da pasta ficou longo demais para o Windows. Use uma pasta base mais curta.'
    import xml.etree.ElementTree as _ET
    if isinstance(e, (_ET.ParseError, ValueError)):
        return 'O XML da nota está incompleto ou ilegível.'
    return f'{type(e).__name__}: {e}'


def _gerar_pdf_nfse(caminho_xml):
    """Gera o DANFSe (PDF) do XML na pasta PDF espelhada. Devolve o caminho do PDF.
    Grava num temporário e troca no fim: se der erro no meio, o PDF antigo continua inteiro."""
    import nfse_danfse
    destino = _destino_pdf(caminho_xml)
    cancelada = caminho_xml.upper().endswith('.CANCELADA.XML')
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    tmp = destino + '.tmp'
    try:
        nfse_danfse.xml_para_pdf(caminho_xml, tmp, cancelada=cancelada)
        os.replace(tmp, destino)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    if cancelada:  # o PDF antigo, sem carimbo, deixa de valer
        antigo = _destino_pdf(re.sub(r'\.CANCELADA\.xml$', '.xml', caminho_xml, flags=re.I))
        try:
            if os.path.exists(antigo):
                os.remove(antigo)
        except OSError:
            pass
    return destino


def _xmls_com_chave(raiz, chave):
    """Todos os XML de NFS-e dentro de `raiz` (recursivo) cuja chave é `chave` — primeiro pelo
    nome do arquivo, depois pelo conteúdo (Id="NFS<chave>"), para achar também XML salvo com
    outro nome (copiado à mão, baixado do portal) que o painel lê pelo conteúdo."""
    if not raiz or not os.path.isdir(raiz):
        return []
    base = glob.escape(raiz)     # nome de empresa com [ ] quebrava o glob (vira "classe de caracteres")
    achados = glob.glob(os.path.join(base, '**', f'{chave}*.xml'), recursive=True)
    if achados:
        return achados
    alvo = f'Id="NFS{chave}"'
    for p in glob.glob(os.path.join(base, '**', '*.xml'), recursive=True) + glob.glob(os.path.join(base, '**', '*.XML'), recursive=True):
        try:
            with open(p, encoding='utf-8', errors='ignore') as f:
                if alvo in f.read(200000):
                    achados.append(p)
        except OSError:
            continue
    return sorted(set(achados))


# ---- Estrutura de pastas por MÊS DE EMISSÃO (pedido do Rafael, 15/10) ----
#   <pasta base>\09-2026\<EMPRESA>\NFS-e\XML\Prestados|Tomados\<chave>.xml
#   <pasta base>\09-2026\<EMPRESA>\NFS-e\PDF\Prestados|Tomados\<chave>.pdf
#   <pasta base>\09-2026\<EMPRESA>\NFS-e\Outros CNPJ\<cnpj>\<chave>.xml
#   <pasta base>\09-2026\<EMPRESA>\NFS-e\Relatórios\...
# Estrutura antiga (até a 1.7.9): <pasta base>\<EMPRESA>\NFS-e\XML\Tomados\2026-09\<chave>.xml — migrada sozinha.
_RE_MES = re.compile(r'^\d{4}-\d{2}$')          # AAAA-MM (subpastas da estrutura antiga)
_RE_MES_BR = re.compile(r'^(\d{2})-(\d{4})$')    # MM-AAAA (pasta do mês na estrutura nova — pedido do Rafael, 15/10)


def _mes_pasta(aaaa_mm):
    """'2026-09' -> '09-2026' (nome da pasta do mês)."""
    m = re.match(r'^(\d{4})-(\d{2})$', aaaa_mm or '')
    return f'{m.group(2)}-{m.group(1)}' if m else (aaaa_mm or 'sem-data')


def _mes_chave(nome):
    """Nome de pasta de mês (MM-AAAA ou AAAA-MM) -> 'AAAA-MM' para comparar/ordenar; None se não for mês."""
    if _RE_MES.match(nome or ''):
        return nome
    m = _RE_MES_BR.match(nome or '')
    if m and 1 <= int(m.group(1)) <= 12:
        return f'{m.group(2)}-{m.group(1)}'
    return None


def _eh_pasta_mes(nome):
    return _mes_chave(nome) is not None or nome == 'sem-data'


def pastas_empresa_nfse(pasta_base, nome_empresa, data_inicial=None, data_final=None):
    """Pastas da empresa em cada mês (<base>/<AAAA-MM>/<empresa>), só os meses do período quando informado,
    mais a pasta antiga <base>/<empresa> se ainda existir."""
    out = []
    if not pasta_base or not os.path.isdir(pasta_base):
        return out
    m_ini = (data_inicial or '')[:7]
    m_fim = (data_final or '')[:7]
    for m in sorted(os.listdir(pasta_base), key=lambda x: _mes_chave(x) or x):
        if not _eh_pasta_mes(m):
            continue
        k = _mes_chave(m)
        if k and ((m_ini and k < m_ini) or (m_fim and k > m_fim)):
            continue
        p = os.path.join(pasta_base, m, nome_empresa)
        if os.path.isdir(p):
            out.append(p)
    antiga = os.path.join(pasta_base, nome_empresa)
    if os.path.isdir(antiga):
        out.append(antiga)
    return out


def migrar_para_mes(pasta_base, nome_empresa):
    """Move tudo da estrutura antiga (<base>/<empresa>/NFS-e/.../AAAA-MM/arquivo) para a nova
    (<base>/AAAA-MM/<empresa>/NFS-e/.../arquivo). Não apaga nada: se o arquivo já existe no destino
    e é igual, só remove a cópia antiga; se é diferente, deixa os dois. Devolve quantos moveu."""
    antiga = os.path.join(pasta_base, nome_empresa)
    raiz = os.path.join(antiga, 'NFS-e')
    if not os.path.isdir(raiz):
        return 0
    try:
        migrar_estrutura_nfse(raiz)
    except OSError:
        pass
    movidos = 0
    for atual, _dirs, arquivos in os.walk(raiz):
        for nome in arquivos:
            origem = os.path.join(atual, nome)
            partes = os.path.relpath(origem, antiga).split(os.sep)[:-1]   # ['NFS-e','XML','Tomados','2026-09']
            mes, novas = None, []
            for parte in partes:
                if mes is None and _eh_pasta_mes(parte):
                    mes = _mes_chave(parte) or parte
                    continue
                if mes is None and re.match(r'^\d{4}-\d{2}-\d{2}', parte):   # Relatórios\2026-09-01_a_2026-09-30
                    mes = parte[:7]
                novas.append(parte)
            if not mes:
                continue
            destino = os.path.join(pasta_base, _mes_pasta(mes), nome_empresa, *novas, nome)
            try:
                if os.path.exists(destino):
                    if os.path.getsize(destino) == os.path.getsize(origem):
                        os.remove(origem)
                    continue
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                shutil.move(origem, destino)
                movidos += 1
            except OSError:
                continue
    for atual, _dirs, _arqs in os.walk(antiga, topdown=False):     # limpa as pastas antigas que ficaram vazias
        try:
            os.rmdir(atual)
        except OSError:
            pass
    return movidos


def garantir_pdf_nfse(pasta_empresa, chave, pasta_base=None):
    """Acha o XML da nota pela chave, gera o PDF se ainda não existir (ou se o XML for
    mais novo) e devolve o caminho do PDF.
    Achado real (Rafael, 14/10): "Não achei o XML dessa nota" com a nota aparecendo no painel.
    O painel lê TODO .xml da pasta da empresa pelo conteúdo; a busca do PDF só olhava
    NFS-e/XML pelo nome do arquivo. Agora procura na pasta da empresa inteira (nome e conteúdo)
    e, se ainda não achar, nas pastas das outras empresas da mesma pasta base."""
    nome_empresa = os.path.basename(os.path.normpath(pasta_empresa))
    if pasta_base:
        try:
            migrar_para_mes(pasta_base, nome_empresa)
        except OSError:
            pass
        raizes = pastas_empresa_nfse(pasta_base, nome_empresa)
    else:
        raizes = [pasta_empresa]
    achados = []
    for r in raizes:                       # primeiro pelo nome em NFS-e\XML de cada mês
        achados = _xmls_com_chave(os.path.join(r, 'NFS-e', 'XML'), chave)
        if achados:
            break
    if not achados:
        for r in raizes:                   # depois a pasta da empresa inteira (nome e conteúdo)
            achados = _xmls_com_chave(r, chave)
            if achados:
                break
    if not achados and pasta_base and os.path.isdir(pasta_base):
        outras = []
        for sub in sorted(os.listdir(pasta_base)):
            cand = os.path.join(pasta_base, sub)
            if _eh_pasta_mes(sub) and os.path.isdir(cand):
                outras += [os.path.join(cand, e) for e in sorted(os.listdir(cand)) if e != nome_empresa]
            elif sub != nome_empresa:
                outras.append(cand)
        for cand in outras:
            achados = _xmls_com_chave(os.path.join(cand, 'NFS-e', 'XML'), chave)
            if achados:
                break
    if not achados:
        raise FileNotFoundError(f'Não achei o XML da nota {chave[-15:]} em "{pasta_empresa}". '
                                'Confira se a pasta de documentos é a mesma usada no download.')
    achados.sort(key=lambda x: (0 if x.upper().endswith('.CANCELADA.XML') else 1, x))
    xml = achados[0]
    pdf = _destino_pdf(xml)
    if (not os.path.exists(pdf)) or os.path.getmtime(pdf) < os.path.getmtime(xml):
        try:
            _gerar_pdf_nfse(xml)
        except Exception as e:
            if os.path.exists(pdf):
                return pdf          # PDF antigo aberto/bloqueado: abre o que já existe em vez de falhar
            raise RuntimeError(_motivo_erro_pdf(e))
    return pdf


def testar_procuracao_adn(cert_path, senha, cnpj_consulta, homologacao=False):
    """Consulta de teste ao ADN (só leitura, NSU 0) com cnpjConsulta de outra raiz: confirma se há procuração
    da empresa para o titular do certificado. Swagger do ADN (01/11/2026): rejeição E2245 = não há procuração;
    resposta aceita traz TipoConsulta = Procuracao; E2220 = autorizado, mas ainda sem documentos."""
    import requests
    cnpj = re.sub(r'\D', '', cnpj_consulta or '')
    if len(cnpj) != 14:
        return {'ok': False, 'erro': 'CNPJ da empresa inválido.'}
    try:
        cert_pem, key_pem, tmp_dir = _extrair_cert_chave_temp(cert_path, senha)
    except Exception as e:
        return {'ok': False, 'erro': f'Não consegui abrir o certificado do escritório: {e}'}
    base_url = 'https://adn.producaorestrita.nfse.gov.br' if homologacao else 'https://adn.nfse.gov.br'
    resp = None
    try:
        for accept in ('application/json', '*/*'):
            try:
                resp = requests.get(f'{base_url}/contribuintes/DFe/0?lote=true&cnpjConsulta={cnpj}', cert=(cert_pem, key_pem),
                                    headers={'Accept': accept, 'Connection': 'close', 'User-Agent': 'FiscoCont+'}, timeout=45)
            except requests.exceptions.RequestException as e:
                return {'ok': False, 'erro': f'Não consegui conectar com a Receita: {e}'}
            try:
                dados = resp.json()
            except ValueError:
                dados = None
            vazia = (resp.status_code == 400 and dados and dados.get('StatusProcessamento') == 'REJEICAO' and not dados.get('Erros'))
            if not vazia:
                break
    finally:
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass
    erros = (dados or {}).get('Erros') or []
    tipo = (dados or {}).get('TipoConsulta') or ''
    cod = [e.get('Codigo') for e in erros]
    if 'E2245' in cod:
        e = next(x for x in erros if x.get('Codigo') == 'E2245')
        return {'ok': False, 'codigo': 'E2245', 'erro': f'Procuração não encontrada (E2245). A Receita respondeu: "{e.get("Descricao", "")}"'}
    if resp is not None and resp.status_code == 200 and (dados or {}).get('LoteDFe') is not None:
        return {'ok': True, 'tipo_consulta': tipo, 'documentos': len(dados.get('LoteDFe') or [])}
    if 'E2220' in cod:
        return {'ok': True, 'tipo_consulta': tipo, 'documentos': 0}
    if erros:
        return {'ok': False, 'codigo': ','.join(c for c in cod if c), 'erro': 'A Receita recusou a consulta: ' + '; '.join(f'{e.get("Codigo")} {e.get("Descricao", "")}' for e in erros)}
    return {'ok': False, 'codigo': 'SEM_MOTIVO', 'erro': f'A Receita respondeu {resp.status_code if resp is not None else "?"} sem informar o motivo. Tente de novo mais tarde. Resposta: {(resp.text if resp is not None else "")[:200]}'}


def baixar_nfse_adn(cert_path, senha, data_inicial, data_final, pasta_base, nome_empresa, cnpj_empresa,
                     nsu_inicial=0, homologacao=False, progresso=None, gerar_pdf=True, cnpj_consulta=None):
    """Baixa NFS-e (emitidas e recebidas) via ADN, filtrando pelo período
    pedido. Salva em pasta_base/MM-AAAA (mês de emissão)/nome_empresa/NFS-e/XML/Prestados|Tomados/chave.xml"""
    import gzip
    import re as _re
    import time as _time
    from datetime import datetime as _dt

    dt_ini = _dt.strptime(data_inicial, '%Y-%m-%d').date()
    dt_fim = _dt.strptime(data_final, '%Y-%m-%d').date()

    import requests

    # achado real (Rafael, 02/12/2026): o ADN fecha a conexão sem responder ("RemoteDisconnected") no meio da
    # varredura, depois da 1ª página — 4 tentativas em ~12 s não bastavam. Agora: 6 tentativas com espera crescente
    # (~1min30 no total) e também nova tentativa quando o ADN responde "ocupado" (429/502/503/504).
    _ESPERAS = (3, 6, 12, 25, 40)

    def _get_com_retry(url, cert_tupla, tentativas=6, accept='application/json'):
        ultimo_erro = None
        ssl_falhas = [0]
        for tentativa in range(1, tentativas + 1):
            try:
                r = requests.get(
                    url, cert=cert_tupla,
                    headers={'Accept': accept, 'Connection': 'close', 'User-Agent': 'FiscoCont+'},
                    timeout=60,
                )
                if r.status_code in (429, 502, 503, 504) and tentativa < tentativas:
                    try:
                        espera = min(60, int(r.headers.get('Retry-After') or 0))
                    except ValueError:
                        espera = 0
                    _time.sleep(max(espera, _ESPERAS[tentativa - 1]))
                    continue
                return r
            except requests.exceptions.SSLError as e:
                # "bad record mac" logo no aperto de mão costuma ser o ADN recusando o certificado de cliente
                # (ele derruba a conexão assim) — insistir 1min30 não resolve: 3 tentativas curtas
                ultimo_erro = e
                ssl_falhas[0] += 1
                if ssl_falhas[0] >= 3:
                    break
                _time.sleep(_ESPERAS[min(tentativa, ssl_falhas[0]) - 1])
            except requests.exceptions.RequestException as e:
                ultimo_erro = e
                if tentativa < tentativas:
                    _time.sleep(_ESPERAS[tentativa - 1])
        raise ultimo_erro

    try:
        migrar_para_mes(pasta_base, nome_empresa)       # estrutura antiga -> pasta por mês de emissão
    except OSError:
        pass

    def pasta_nfse_mes(mes):
        return os.path.join(pasta_base, _mes_pasta(mes), nome_empresa, 'NFS-e')

    cert_path_pem, key_path_pem, tmp_dir = _extrair_cert_chave_temp(cert_path, senha)
    cert_info = _resumo_cert_pem(cert_path_pem)
    if cert_info.get('vencido'):
        for _p in (cert_path_pem, key_path_pem):      # não deixa a chave privada em arquivo temporário
            try:
                os.remove(_p)
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass
        return {'erro': f"O certificado usado está VENCIDO ({cert_info['texto']}). Cadastre o certificado novo da empresa. Nada foi baixado.",
                'salvos': 0, 'paginas_lidas': 0}
    base_url = 'https://adn.producaorestrita.nfse.gov.br' if homologacao else 'https://adn.nfse.gov.br'
    salvos, ignorados_fora_periodo, paginas = 0, 0, 0
    canceladas_qtd = 0
    outros_cnpj = 0
    nsu = int(nsu_inicial or 0)
    ultimo_nsu_visto = nsu
    erro = None
    aviso = None
    rejeicoes_vazias = 0
    retomar_nsu = None
    marcos = {}      # 'AAAA-MM' (DataHoraGeracao da Receita) -> menor NSU visto: o próximo download começa perto do período
    nsus_vistos = set()
    tentou_cnpj_consulta = False
    variante = {'accept': 'application/json', 'lote': True}
    variantes = [{'accept': '*/*', 'lote': True}, {'accept': 'text/plain', 'lote': False}]

    # Duas passagens: primeiro junta tudo (notas + eventos) na memória, só
    # grava em disco no final — necessário porque o evento de cancelamento
    # pode chegar ANTES ou DEPOIS da nota original na sequência do NSU, não
    # dá pra decidir "salvar ou não" durante a própria varredura.
    notas_brutas = []       # (chave, xml_texto, item)
    chaves_canceladas = set()

    # Códigos numéricos de cancelamento vistos em fontes diferentes (a
    # documentação pública não é 100% consistente entre si sobre qual é o
    # "oficial") — checa todos, não só um, pra não depender de acertar
    # logo de cara qual a Receita realmente usa.
    _CODIGOS_EVENTO_CANCELAMENTO = ('e110001', 'e101101', 'e105101', 'e105102')

    def _talvez_chave_cancelada(item, xml_texto):
        """Acha a chave de uma nota referenciada por um evento de
        cancelamento — sem confiar num único campo (achado real: a doc
        pública não é 100% consistente sobre o nome exato desses campos
        pra NFS-e Nacional), checa várias pistas ao mesmo tempo: tanto o
        texto ("Cancelamento") quanto os códigos numéricos conhecidos —
        caso o XML do evento só traga o código, sem o texto por extenso
        (que pode ser só uma tradução feita pelo próprio portal na tela,
        não algo realmente presente no XML)."""
        tipo_evento = (item.get('TipoEvento') or '').lower()
        texto_evento = tipo_evento + ' ' + xml_texto[:2000]
        parece_cancelamento = (
            bool(_re.search(r'cancel', texto_evento, _re.I))
            or any(cod in texto_evento.lower() for cod in _CODIGOS_EVENTO_CANCELAMENTO)
        )
        if not parece_cancelamento:
            return None
        m = (_re.search(r'chNFSe["\s:>]+(\d{50})', xml_texto)
             or _re.search(r'chave["\s:>]+(\d{50})', xml_texto, _re.I)
             or _re.search(r'>(\d{50})<', xml_texto))
        return m.group(1) if m else None

    try:
        while True:
            try:
                # filial com o certificado da matriz: o ADN aceita o parâmetro opcional cnpjConsulta
                # (mesma raiz de 8 dígitos do CNPJ do certificado) e devolve os documentos desse CNPJ
                # lote=true: devolve os próximos documentos (até 50) a partir do NSU. Sem ele, o ADN trata a consulta
                # como a de UM documento — e no NSU 0 responde 400 "REJEICAO" sem motivo (achado real, Rafael, 01/11).
                qs = (['lote=true'] if variante['lote'] else []) + ([f'cnpjConsulta={cnpj_consulta}'] if cnpj_consulta else [])
                url = f'{base_url}/contribuintes/DFe/{nsu}' + ('?' + '&'.join(qs) if qs else '')
                if paginas:
                    _time.sleep(0.5)    # uma pausa curta entre as páginas: consultas em rajada fazem o ADN derrubar a conexão
                resp = _get_com_retry(url, (cert_path_pem, key_path_pem), accept=variante['accept'])
            except requests.exceptions.SSLError as e:
                if paginas > 0:
                    retomar_nsu = nsu
                    aviso = (f'A conexão segura com o Ambiente Nacional da NFS-e caiu no meio do download, depois de {paginas} página(s), '
                             'mesmo tentando de novo por cerca de 1 minuto e meio. As notas lidas até aqui foram salvas. '
                             'Clique em baixar de novo (mesmo período): o sistema continua de onde parou.')
                    break
                if _re.search(r'BAD_RECORD_MAC|DECRYPTION_FAILED', str(e), _re.I):
                    # achado real (Rafael, 02/12/2026): sempre na 1ª consulta e sempre nas mesmas empresas. O ADN derruba
                    # a conexão com esse erro quando NÃO aceita o certificado de cliente apresentado no aperto de mão.
                    erro = ('A Receita (Ambiente Nacional da NFS-e) recusou a conexão segura logo no início, nas 3 tentativas. '
                            'Quando isso acontece sempre com a mesma empresa, o mais provável é o ADN não ter aceitado o certificado '
                            f"usado: {cert_info.get('texto') or 'dados do certificado indisponíveis'}. Confira se o certificado é o A1 "
                            'atual da empresa (ou do escritório, com procuração), se não foi revogado/substituído, e cadastre de novo o '
                            '.pfx mais recente. Se o mesmo certificado entra no Emissor Nacional da NFS-e e mesmo assim dá este erro, '
                            'tente de novo mais tarde. Nada foi baixado. '
                            f'Detalhe técnico: {e}')
                    break
                if _re.search(r'UNEXPECTED_EOF|EOF occurred|connection reset', str(e), _re.I):
                    erro = ('A conexão segura com o Ambiente Nacional da NFS-e (Receita) caiu durante a consulta, mesmo tentando '
                            'de novo. Costuma ser falha passageira da conexão (do ADN ou da internet) — tente de novo em alguns '
                            f'minutos. Nada foi baixado desta vez. Detalhe técnico: {e}')
                    break
                erro = ('Falha de conexão segura (TLS) com a Receita, mesmo tentando de novo várias vezes. '
                        'Costuma ser antivírus com "inspeção de HTTPS" ativada, VPN, ou instabilidade na rede — '
                        'tente desativar temporariamente a inspeção de HTTPS do antivírus pra esse programa, ou '
                        f'testar em outra rede. Detalhe técnico: {e}')
                break
            except requests.exceptions.RequestException as e:
                if paginas > 0:
                    # já tinha lido páginas: guarda o que veio e deixa o ponto para continuar dali no próximo download
                    retomar_nsu = nsu
                    aviso = (f'O Ambiente Nacional da NFS-e (Receita) derrubou a conexão no meio do download, depois de {paginas} '
                             f'página(s), mesmo tentando de novo por cerca de 1 minuto e meio. As notas lidas até aqui foram salvas. '
                             'Clique em baixar de novo (mesmo período): o sistema continua de onde parou, sem repetir o que já veio.')
                else:
                    erro = ('O Ambiente Nacional da NFS-e (Receita) fechou a conexão sem responder, mesmo tentando 6 vezes por '
                            'cerca de 1 minuto e meio. Costuma ser instabilidade ou excesso de consultas no próprio ADN — '
                            'tente de novo em alguns minutos. Nada foi baixado desta vez. '
                            f'Detalhe técnico: {e}')
                break
            try:
                dados = resp.json()
            except ValueError:
                dados = None
            sem_documentos = dados and any(
                e.get('Codigo') == 'E2220' for e in (dados.get('Erros') or [])
            )
            if sem_documentos:
                break
            # achado real (Rafael, 01/11): o ADN às vezes devolve 400 "REJEICAO" sem nenhum erro e sem lote
            # ({"TipoConsulta":"InscricaoCertificado","StatusProcessamento":"REJEICAO","Erros":[]...}) — sem motivo,
            # não dá para afirmar a causa. Tenta de novo duas vezes com pausa; se já tinha lido páginas, guarda o que
            # veio e avisa; se foi logo na primeira consulta, explica o que conferir.
            rejeicao_vazia = (resp.status_code == 400 and dados and dados.get('StatusProcessamento') == 'REJEICAO'
                              and not dados.get('Erros') and not dados.get('LoteDFe'))
            if rejeicao_vazia:
                rejeicoes_vazias += 1
                # Desde 01/11/2026 o Sistema Nacional aceita acesso às APIs por representação (em nome de terceiros).
                # Consulta "pelo CNPJ do certificado" (TipoConsulta InscricaoCertificado) passou a voltar REJEICAO sem
                # motivo: tenta informar o próprio CNPJ da empresa no cnpjConsulta (mesma raiz, aceito pelo ADN).
                if not cnpj_consulta and cnpj_empresa and len(re.sub(r'\D', '', cnpj_empresa)) == 14 and paginas == 0:
                    cnpj_consulta = re.sub(r'\D', '', cnpj_empresa)
                    tentou_cnpj_consulta = True
                    continue
                # outras formas da mesma consulta, todas dentro da documentação da API (swagger de 01/11/2026):
                # aceitar qualquer formato na resposta (a API declara text/plain) e omitir lote (o padrão já é true)
                if paginas == 0 and variantes:
                    variante = variantes.pop(0)
                    continue
                if rejeicoes_vazias <= 2:
                    _time.sleep(6 * rejeicoes_vazias)
                    continue
                if paginas > 0:
                    aviso = (f'A Receita parou de responder normalmente a partir do NSU {nsu} (respondeu "REJEICAO" sem informar '
                             'o motivo, mesmo tentando de novo). As notas lidas até aqui foram salvas. Rode o download de novo '
                             'mais tarde para conferir se não ficou nota para trás.')
                else:
                    erro = ('A Receita recusou a consulta de NFS-e (400 · REJEICAO) sem informar o motivo, mesmo tentando '
                            'de várias formas (pelo certificado, pelo CNPJ da empresa e com outros formatos de resposta). '
                            'Pela documentação da API publicada pela Receita em 01/11/2026, toda rejeição deveria trazer um código '
                            'de erro — resposta sem código indica falha do próprio Ambiente Nacional. Nada foi baixado. Confira: (1) se o certificado é desta empresa e está válido; '
                            '(2) se o município da empresa usa a NFS-e Nacional ou compartilha as notas com o Ambiente Nacional — '
                            'se não compartilha, as notas podem não estar no ADN; (3) tente de novo mais tarde, pode ser instabilidade do ADN. '
                            f'Resposta da Receita: {resp.text[:300]}')
                break
            rejeicoes_vazias = 0
            # achado real (Rafael, 02/12/2026): a recusa por falta de procuração vem com HTTP 400 — o teste do código HTTP
            # vinha antes e a tela mostrava o JSON cru. Agora os erros que a Receita informa são lidos primeiro.
            if dados and dados.get('Erros'):
                e2245 = next((e for e in dados['Erros'] if e.get('Codigo') == 'E2245'), None)
                if e2245:
                    desc = str(e2245.get('Descricao', ''))
                    docs = [_re.sub(r'\D', '', x) for x in _re.findall(r'\d[\d./-]{12,}\d', desc)]
                    fmt = lambda c: f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c
                    if len(docs) >= 2:
                        erro = (f'Sem procuração (E2245): a empresa {fmt(docs[0])} não deu procuração ao CNPJ {fmt(docs[1])}, '
                                'que é o titular do certificado usado no download. Confira: (1) se este é o certificado do escritório, '
                                'a empresa precisa outorgar a procuração para ele no Portal de Serviços da Receita Federal '
                                '(servicos.receitafederal.gov.br); (2) se a ideia era usar o certificado da própria empresa, o certificado '
                                'cadastrado para ela é de outro CNPJ — troque o certificado no cadastro. Nada foi baixado.')
                    else:
                        erro = ('Sem procuração (E2245): a empresa não deu procuração ao titular do certificado usado no download '
                                f'("{desc}"). A empresa precisa outorgar a procuração no Portal de Serviços da Receita Federal '
                                '(servicos.receitafederal.gov.br), ou o certificado cadastrado precisa ser o da própria empresa. Nada foi baixado.')
                else:
                    erro = 'A Receita recusou a consulta: ' + '; '.join(
                        f"{e.get('Codigo', '')} — {e.get('Descricao', '')}".strip(' —') for e in dados['Erros'])
                break
            if resp.status_code != 200:
                erro = f'A Receita respondeu {resp.status_code}: {resp.text[:300]}'
                break
            if dados is None:
                erro = 'A Receita respondeu algo que não consegui interpretar (não é JSON válido).'
                break

            lote = dados.get('LoteDFe') or []
            paginas += 1
            if progresso:
                try:
                    progresso(paginas, salvos)
                except Exception:
                    pass
            if not lote:
                break

            nsu_antes = ultimo_nsu_visto
            for item in lote:
                nsu_item = int(item.get('NSU', nsu))
                if nsu_item in nsus_vistos:      # o NSU pedido pode voltar repetido no lote seguinte
                    continue
                nsus_vistos.add(nsu_item)
                ultimo_nsu_visto = max(ultimo_nsu_visto, nsu_item)
                ym = str(item.get('DataHoraGeracao') or '')[:7]
                if _re.match(r'\d{4}-\d{2}$', ym) and nsu_item < marcos.get(ym, 10 ** 12):
                    marcos[ym] = nsu_item

                xml_b64 = item.get('ArquivoXml')
                if not xml_b64:
                    continue
                try:
                    xml_bytes = gzip.decompress(base64.b64decode(xml_b64))
                    xml_texto = xml_bytes.decode('utf-8')
                except Exception:
                    continue

                if (item.get('TipoDocumento') or '').upper() != 'NFSE':
                    # não é a nota em si — pode ser evento (cancelamento,
                    # manifestação etc.). Só nos interessa se for cancelamento.
                    chave_cancelada = _talvez_chave_cancelada(item, xml_texto)
                    if chave_cancelada:
                        chaves_canceladas.add(chave_cancelada)
                    continue

                # uma só regra de período, a mesma do relatório: a EMISSÃO que está dentro do XML
                # (a DataHoraGeracao da Receita só entra se o XML não trouxer a data)
                data_doc = _data_da_nota(xml_texto, item)
                if data_doc and not (dt_ini <= data_doc <= dt_fim):
                    ignorados_fora_periodo += 1
                    continue

                # achado real (Rafael, 30/09): usar só o campo ChaveAcesso do
                # JSON da Receita pra nomear o arquivo é arriscado — quando
                # esse campo vem vazio (acontece), o arquivo era salvo como
                # "nsu_1234.xml", só que o painel (e o botão de PDF de cada
                # nota) sempre mostra a chave de 50 dígitos que vem de DENTRO
                # do próprio XML — daí o botão de PDF nunca achava o arquivo,
                # mesmo ele existindo. Agora extrai a mesma chave do XML em
                # ambos os lugares, pra nunca divergir.
                chave_xml_m = _re.search(r'Id="NFS(\d{50})"', xml_texto)
                chave = (chave_xml_m.group(1) if chave_xml_m else '') or item.get('ChaveAcesso') or f'nsu_{nsu_item}'
                competencia = data_doc.strftime('%Y-%m') if data_doc else 'sem-data'
                # achado real (Rafael, 14/10 — Auto Posto Patrão): nota de OUTRO estabelecimento da mesma raiz
                # (tomador = matriz/outra filial) caía em "Tomados" desta empresa. O Domínio recusa na importação
                # ("Inscrição Federal do arquivo diferente da empresa ativa") e o painel não mostrava a nota.
                # Agora só vai para Prestados/Tomados o que tem ESTE CNPJ como prestador, tomador ou intermediário.
                prest_doc, toma_doc, interm_doc = _participantes_nfse(xml_texto)
                if cnpj_empresa and prest_doc == cnpj_empresa:
                    subpasta = os.path.join('XML', 'Prestados')
                elif not cnpj_empresa or cnpj_empresa in (toma_doc, interm_doc):
                    subpasta = os.path.join('XML', 'Tomados')
                else:
                    subpasta = os.path.join('Outros CNPJ', toma_doc or prest_doc or 'sem-cnpj')
                    outros_cnpj += 1
                notas_brutas.append((chave, xml_texto, subpasta, competencia))

            if ultimo_nsu_visto <= nsu_antes:   # nada novo neste lote: fim da fila (evita repetir a mesma página)
                break
            nsu = ultimo_nsu_visto
    finally:
        for p in (cert_path_pem, key_path_pem):
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass

    # segunda passagem: só agora sabemos quais chaves foram canceladas
    # (o evento podia ter chegado antes OU depois da nota na sequência do
    # NSU) — grava com sufixo .CANCELADA no nome quando for o caso, pra
    # ficar visível no Explorer e a análise saber excluir dos totais.
    # nota de outro CNPJ que já tinha sido gravada em XML\Tomados por versão anterior: tira de lá
    for chave, _x, subpasta, competencia in notas_brutas:
        if subpasta.startswith('Outros CNPJ'):
            for velho in glob.glob(os.path.join(glob.escape(os.path.join(pasta_nfse_mes(competencia), 'XML')), '*', glob.escape(chave) + '*.xml')):
                try:
                    os.remove(velho)
                    pdf_velho = _destino_pdf(velho)
                    if os.path.exists(pdf_velho):
                        os.remove(pdf_velho)
                except OSError:
                    pass
    # download retomado: o cancelamento pode chegar agora para uma nota gravada na parte anterior do download
    if nsu_inicial and chaves_canceladas:
        ja_nesta = {c for c, _x, _s, _m in notas_brutas}
        for chave in chaves_canceladas - ja_nesta:
            for velho in glob.glob(os.path.join(glob.escape(pasta_base), '*', glob.escape(nome_empresa), 'NFS-e', 'XML', '*', glob.escape(chave) + '.xml')):
                try:
                    os.replace(velho, velho[:-4] + '.CANCELADA.xml')
                    canceladas_qtd += 1
                except OSError:
                    pass
    pdfs_gerados, pdfs_erro = 0, 0
    pdfs_erros_det = []     # [{nnfse, chave, motivo}] — achado real (Rafael, 14/10): "1 com erro ao gerar" sem dizer qual nem por quê
    for chave, xml_texto, subpasta, competencia in notas_brutas:
        pasta_xml = os.path.join(pasta_nfse_mes(competencia), subpasta)
        os.makedirs(pasta_xml, exist_ok=True)
        normal = os.path.join(pasta_xml, f'{chave}.xml')
        cancelado = os.path.join(pasta_xml, f'{chave}.CANCELADA.xml')
        if chave in chaves_canceladas or os.path.exists(cancelado):
            destino = cancelado
            canceladas_qtd += 1
            if os.path.exists(normal):
                os.remove(normal)  # a mesma nota não pode existir como autorizada E cancelada
        else:
            destino = normal
        # só regrava o XML se mudou: regravar à toa deixava o XML "mais novo" que o PDF e forçava
        # gerar o PDF de novo — e se esse PDF estivesse aberto no leitor, o Windows bloqueia a gravação
        mudou = True
        try:
            with open(destino, encoding='utf-8') as f:
                mudou = f.read() != xml_texto
        except OSError:
            pass
        if mudou:
            with open(destino, 'w', encoding='utf-8') as f:
                f.write(xml_texto)
        salvos += 1
        if gerar_pdf:
            pdf = _destino_pdf(destino)
            if os.path.exists(pdf) and os.path.getmtime(pdf) >= os.path.getmtime(destino):
                pdfs_gerados += 1          # já existe e está em dia
                continue
            try:
                _gerar_pdf_nfse(destino)
                pdfs_gerados += 1
            except Exception as e:
                pdfs_erro += 1
                nn = _re.search(r'<nNFSe>(\d+)</nNFSe>', xml_texto)
                pdfs_erros_det.append({'nnfse': nn.group(1) if nn else '', 'chave': chave, 'motivo': _motivo_erro_pdf(e)})

    return {
        'erro': erro, 'aviso': aviso, 'consulta_com_cnpj': tentou_cnpj_consulta, 'salvos': salvos, 'ignorados_fora_periodo': ignorados_fora_periodo,
        'canceladas': canceladas_qtd, 'pdfs_gerados': pdfs_gerados, 'pdfs_erro': pdfs_erro, 'pdfs_erros': pdfs_erros_det,
        'outros_cnpj': outros_cnpj,
        'paginas_lidas': paginas, 'ultimo_nsu': ultimo_nsu_visto, 'retomar_nsu': retomar_nsu, 'nsu_inicial': int(nsu_inicial or 0), 'marcos': marcos,
        'pasta': (pasta_nfse_mes(max((c for _a, _b, _s, c in notas_brutas), key=lambda c: (c != 'sem-data', c)))
                  if notas_brutas else pasta_base),
        'pastas': sorted({pasta_nfse_mes(c) for _a, _b, _s, c in notas_brutas}),
    }


def analisar_nfse(caminhos, cnpj_empresa, data_inicial=None, data_final=None):
    """Lê os XML de NFS-e já baixados e monta a análise agregada. Notas
    canceladas (sufixo .CANCELADA.xml no nome, posto na hora do download)
    aparecem juntas na lista, com um selo de status — mas ficam de fora dos
    totais em R$ (KPIs, valor total, top parceiros), com um total próprio
    separado, igual ao pedido do Rafael depois de ver como o Portal
    Nacional mostra (✓ Autorizada / ✗ Cancelada, na mesma listagem).

    Achado real (Rafael, 26/09): a pasta acumula downloads de vários
    períodos ao longo do tempo (é uma boa coisa, forma um arquivo
    histórico) — mas o painel não pode misturar tudo junto quando o
    pedido foi só de um mês específico. `data_inicial`/`data_final`,
    quando passados, filtram pela data de EMISSÃO da própria nota (não pela
    competência nem pela pasta onde ela está salva) antes de somar qualquer coisa:
    uma nota emitida em 03/09 com competência de agosto entra no período de
    setembro, e só nele."""
    from datetime import datetime as _dt
    dt_ini = _dt.strptime(data_inicial, '%Y-%m-%d').date() if data_inicial else None
    dt_fim = _dt.strptime(data_final, '%Y-%m-%d').date() if data_final else None

    canc = {os.path.basename(p)[:-len('.CANCELADA.xml')] for p in caminhos if p.upper().endswith('.CANCELADA.XML')}
    caminhos = [p for p in caminhos if p.upper().endswith('.CANCELADA.XML') or os.path.basename(p)[:-4] not in canc]
    # Achado real (Rafael, 04/11/2026 · Truck Center): a mesma nota aparecia 2 vezes no painel. O mesmo XML pode existir
    # em mais de uma pasta do período (pasta do mês nos dois formatos, 10-2026 e 2026-10, ou a estrutura antiga): cada
    # chave entra UMA vez só. A versão cancelada tem prioridade sobre a autorizada.
    caminhos = sorted(caminhos, key=lambda p: (0 if p.upper().endswith('.CANCELADA.XML') else 1, p))
    vistas = set()
    duplicadas = 0
    notas = []
    outras = []
    for p in caminhos:
        cancelada = p.upper().endswith('.CANCELADA.XML')
        try:
            d = parse_nfse_xml(p)
        except Exception:
            continue
        if not d['nnfse']:
            continue
        chave_unica = d.get('chave') or ('n', d['nnfse'], d.get('prestador_cnpj'), (d.get('emissao') or '')[:10])
        if chave_unica in vistas:
            duplicadas += 1
            continue
        vistas.add(chave_unica)
        if dt_ini or dt_fim:
            try:
                data_nota = _dt.strptime(d['emissao'][:10], '%Y-%m-%d').date()
            except (ValueError, TypeError):
                data_nota = None
            if data_nota:
                if dt_ini and data_nota < dt_ini:
                    continue
                if dt_fim and data_nota > dt_fim:
                    continue
        if d['prestador_cnpj'] == cnpj_empresa:
            papel, parc_cnpj, parc_nome, parc_doc = 'emitida', d['tomador_cnpj'], d['tomador_nome'], d['tomador_doc_tipo']
        elif d['tomador_cnpj'] == cnpj_empresa:
            papel, parc_cnpj, parc_nome, parc_doc = 'recebida', d['prestador_cnpj'], d['prestador_nome'], d['prestador_doc_tipo']
        else:
            papel, parc_cnpj, parc_nome, parc_doc = 'desconhecida', '', '', ''
        d['papel'] = papel
        d['parceiro_cnpj'] = parc_cnpj
        d['parceiro_nome'] = parc_nome
        d['parceiro_doc_tipo'] = parc_doc
        d['cancelada'] = cancelada
        if papel == 'desconhecida':
            # nota de outro CNPJ (ex.: da matriz, na pasta da filial): fica fora dos totais e das listas
            d['outro_cnpj'] = d['tomador_cnpj'] or d['prestador_cnpj']
            outras.append(d)
            continue
        notas.append(d)

    validas = [n for n in notas if not n['cancelada']]
    canceladas = [n for n in notas if n['cancelada']]
    com_ret = [n for n in notas if n['retido']]        # lista pra exibir: inclui canceladas (com o selo)
    sem_ret = [n for n in notas if not n['retido']]     # idem
    emitidas = sum(1 for n in validas if n['papel'] == 'emitida')
    recebidas = sum(1 for n in validas if n['papel'] == 'recebida')
    valor_emitidas = round(sum(n['vserv'] for n in validas if n['papel'] == 'emitida'), 2)
    valor_recebidas = round(sum(n['vserv'] for n in validas if n['papel'] == 'recebida'), 2)

    por_parceiro = {}
    for n in validas:  # cancelada não entra no ranking de parceiros
        chave = n['parceiro_cnpj'] or '?'
        g = por_parceiro.setdefault(chave, {'nome': n['parceiro_nome'] or 'Desconhecido', 'qtd': 0, 'valor': 0.0})
        g['qtd'] += 1
        g['valor'] += n['vserv']
    top_parceiros = sorted(por_parceiro.values(), key=lambda g: -g['valor'])

    # inconsistência de retenção (PIS/COFINS/CSLL) — só entre as válidas, não
    # faz sentido sinalizar isso numa nota que já está cancelada
    inconsistencias_piscofins = sorted(
        [n for n in validas if n['inconsistencia_piscofins']],
        key=lambda n: n['emissao'], reverse=True)

    return {
        'duplicadas_ignoradas': duplicadas,
        'total_notas': len(validas), 'total_valor': round(sum(n['vserv'] for n in validas), 2),
        'qtd_com_retencao': sum(1 for n in com_ret if not n['cancelada']),
        'valor_com_retencao': round(sum(n['vserv'] for n in com_ret if not n['cancelada']), 2),
        'qtd_sem_retencao': sum(1 for n in sem_ret if not n['cancelada']),
        'valor_sem_retencao': round(sum(n['vserv'] for n in sem_ret if not n['cancelada']), 2),
        'emitidas': emitidas, 'recebidas': recebidas,
        'valor_emitidas': valor_emitidas, 'valor_recebidas': valor_recebidas,
        'qtd_canceladas': len(canceladas), 'valor_canceladas': round(sum(n['vserv'] for n in canceladas), 2),
        'notas_com_retencao': sorted(com_ret, key=lambda n: n['emissao'], reverse=True),
        'notas_sem_retencao': sorted(sem_ret, key=lambda n: n['emissao'], reverse=True),
        'top_parceiros': top_parceiros[:10],
        'inconsistencias_piscofins': inconsistencias_piscofins,
        'notas_pf_com_retencao': sorted([n for n in validas if n.get('pf_com_retencao')], key=lambda n: n['emissao'], reverse=True),
        'qtd_pf_com_retencao': sum(1 for n in validas if n.get('pf_com_retencao')),
        'notas_outro_cnpj': sorted(outras, key=lambda n: n['emissao'], reverse=True),
        'qtd_outro_cnpj': len(outras),
    }


_NFSE_CORES = ['#e8632b', '#1f2a5a', '#0ea472', '#8b5cf6', '#d4711a', '#2563eb', '#db2777', '#14b8a6']


def _bloco_prestados_tomados(dados):
    """Comparativo Prestados × Tomados em colunas — pedido do Rafael, 29/09:
    modelo de colunas verticais, animado (cresce do chão + número contando
    ao carregar), grande, sem cortar texto. Fica entre os KPIs/avisos e o
    resto do painel, porque Prestados×Tomados é a divisão de nível mais alto
    (antes até do com×sem retenção, que é uma subdivisão de cada um)."""
    ve, vr = dados.get('valor_emitidas', 0), dados.get('valor_recebidas', 0)
    maior = max(ve, vr, 1)
    # altura mínima visível pra coluna não "sumir" quando um lado é muito
    # maior que o outro (achado real testando com dados de verdade, 29/09)
    alt_p = max(6, round(160 * ve / maior)) if ve else 0
    alt_t = max(6, round(160 * vr / maior)) if vr else 0
    return f'''<div class="card">
  <h3><span class="dot"></span>Serviços Prestados × Tomados</h3>
  <div style="display:flex;align-items:flex-end;justify-content:center;gap:64px;height:220px;padding-top:12px">
    <div style="display:flex;flex-direction:column;align-items:center;gap:10px;height:100%;justify-content:flex-end">
      <span id="ptNumPrest" style="font-size:16px;font-weight:800;color:var(--navy)">R$ 0,00</span>
      <div id="ptColPrest" style="width:96px;height:0px;background:#1f2a5a;border-radius:8px 8px 0 0;transition:height 1.1s cubic-bezier(.2,.8,.2,1)" data-alvo="{alt_p}"></div>
      <span style="font-size:13px;color:var(--ink2)">Prestados · {dados.get('emitidas', 0)} nota(s)</span>
    </div>
    <div style="display:flex;flex-direction:column;align-items:center;gap:10px;height:100%;justify-content:flex-end">
      <span id="ptNumTom" style="font-size:16px;font-weight:800;color:#e8632b">R$ 0,00</span>
      <div id="ptColTom" style="width:96px;height:0px;background:#e8632b;border-radius:8px 8px 0 0;transition:height 1.1s cubic-bezier(.2,.8,.2,1) .15s" data-alvo="{alt_t}"></div>
      <span style="font-size:13px;color:var(--ink2)">Tomados · {dados.get('recebidas', 0)} nota(s)</span>
    </div>
  </div>
</div>
<script>
(function(){{
  requestAnimationFrame(function(){{
    setTimeout(function(){{
      var cp = document.getElementById('ptColPrest'), ct = document.getElementById('ptColTom');
      cp.style.height = cp.dataset.alvo + 'px';
      ct.style.height = ct.dataset.alvo + 'px';
    }}, 150);
  }});
  function contar(id, alvo, atraso){{
    var el = document.getElementById(id), inicio = null;
    function passo(ts){{
      if (!inicio) inicio = ts;
      var p = Math.min(1, (ts - inicio) / 1100);
      var facil = 1 - Math.pow(1 - p, 3);
      el.textContent = 'R$ ' + (alvo * facil).toLocaleString('pt-BR', {{minimumFractionDigits: 2, maximumFractionDigits: 2}});
      if (p < 1) requestAnimationFrame(passo);
    }}
    setTimeout(function(){{ requestAnimationFrame(passo); }}, atraso);
  }}
  contar('ptNumPrest', {ve}, 150);
  contar('ptNumTom', {vr}, 300);
}})();
</script>'''


def _bloco_inconsistencias_piscofins(inconsistencias):
    """Quadro de aviso, só aparece quando encontra pelo menos 1 caso — pedido
    do Rafael, 29/09: não vira mais uma coisa que a equipe aprende a
    ignorar. Cobre situação × valor de PIS/COFINS/CSLL e de ISS, e as notas
    "Não retido" cujo Total das Retenções / Valor Líquido mostram desconto."""
    if not inconsistencias:
        return ''
    linhas = ''.join(
        f'<div style="background:#fff;border-radius:8px;padding:8px 10px;font-size:12px;margin-bottom:8px">'
        f'<div style="display:flex;justify-content:space-between;margin-bottom:3px">'
        f'<span style="font-weight:700">NFS-e {_esc(n["nnfse"])} · {_esc(n["parceiro_nome"])[:34]}</span>'
        f'<span style="color:var(--ink2)">{_fmt_emissao_nfse(n)}</span></div>'
        f'<div style="color:#791f1f">{_esc(n["inconsistencia_piscofins"])}</div></div>'
        for n in inconsistencias
    )
    plural = 's' if len(inconsistencias) != 1 else ''
    return (
        f'<div class="card" style="background:#fcebeb;border:1px solid #f0a5a5;margin-bottom:14px">'
        f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">'
        f'<span style="font-size:13px;font-weight:700;color:#501313">⚠ {len(inconsistencias)} nota{plural} com retenção divergente — atenção</span>'
        f'<span style="margin-left:auto;font-size:11px;color:#791f1f">situação da nota × valores do XML</span></div>'
        f'{linhas}</div>'
    )


def _bloco_pf_com_retencao(notas):
    """Quadro laranja (animado) com as notas de tomador pessoa física (CPF) que vieram com retenção —
    pedido do Rafael, 14/10: identificar e separar, porque PF em regra não retém."""
    if not notas:
        return ''
    total_ret = round(sum(n['total_retido'] for n in notas), 2)
    linhas = ''.join(
        f'<div class="pf-item" style="animation-delay:{0.08 * i:.2f}s">'
        f'<div style="display:flex;justify-content:space-between;gap:10px;margin-bottom:3px">'
        f'<span style="font-weight:700">NFS-e {_esc(n["nnfse"])} · {_esc(n["tomador_nome"])[:34]} '
        f'<span style="font-weight:400;color:var(--ink2)">CPF {_esc(n["tomador_cnpj"])}</span></span>'
        f'<span style="color:var(--ink2);white-space:nowrap">{_fmt_emissao_nfse(n)} · R$ {_brl(n["vserv"])}</span></div>'
        f'<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:4px">'
        + ''.join(f'<span class="pf-trib">{_esc(r["tributo"])} R$ {_brl(r["valor"])}</span>' for r in n['retencoes_detalhe'])
        + (f'<span class="pf-trib">{_esc(", ".join(n.get("pf_tributos") or []))} sem valor</span>' if not n['retencoes_detalhe'] else '')
        + '</div></div>'
        for i, n in enumerate(notas))
    return (
        f'<div class="card pf-box">'
        f'<div style="display:flex;align-items:center;gap:14px;margin-bottom:12px">'
        f'<div class="pf-num"><b class="pfcnt" data-alvo="{len(notas)}">0</b><span>nota(s)</span></div>'
        f'<div><div style="font-size:15px;font-weight:800;color:#7c2d12">Retenção em nota de Pessoa Física (CPF)</div>'
        f'<div style="font-size:12px;color:#9a3412">R$ {_brl(total_ret)} retidos · pessoa física, em regra, não faz retenção na fonte — '
        f'essas notas foram separadas da lista "Com retenção".</div></div></div>'
        f'{linhas}</div>'
    )


def _bloco_outro_cnpj(notas):
    """Notas encontradas na pasta da empresa que são de OUTRO CNPJ (ex.: tomador = matriz numa pasta de
    filial). Ficam fora dos totais — pedido do Rafael, 14/10 (o Domínio recusa: "Inscrição Federal do
    arquivo diferente da empresa ativa")."""
    if not notas:
        return ''
    linhas = ''.join(
        f'<tr><td>{_fmt_emissao_nfse(n)}</td><td>NFS-e {_esc(n["nnfse"])}</td>'
        f'<td>{_esc(n["prestador_nome"])[:30]}</td>'
        f'<td>{_esc(n["tomador_nome"])[:30]}<br><span style="font-size:10px;color:var(--ink2)">{_esc(n.get("tomador_doc_tipo") or "CNPJ")}: {_esc(n["tomador_cnpj"] or "—")}</span></td>'
        f'<td style="text-align:right">R$ {_brl(n["vserv"])}</td>'
        f'<td class="col-pdf" style="text-align:center"><button type="button" class="btn-pdf" data-chave="{_esc(n["chave"])}">PDF</button></td></tr>'
        for n in notas)
    return (
        f'<div class="card" style="background:#f3f4fb;border:1px solid #c9ceea">'
        f'<h3><span class="dot" style="background:#6b7392"></span>{len(notas)} nota(s) de outro CNPJ nesta pasta — fora dos totais</h3>'
        f'<div style="font-size:12px;color:var(--ink2);margin-bottom:8px">O prestador e o tomador destas notas não são o CNPJ desta empresa '
        f'(ex.: nota da matriz baixada junto com a filial). Não importe estas notas nesta empresa no Domínio — elas pertencem ao CNPJ do tomador.</div>'
        f'<table style="width:100%;border-collapse:collapse;font-size:12px"><thead><tr>'
        f'<th style="text-align:left;padding:6px">Emissão</th><th style="text-align:left;padding:6px">Nota</th><th style="text-align:left;padding:6px">Prestador</th>'
        f'<th style="text-align:left;padding:6px">Tomador (CNPJ da nota)</th><th style="text-align:right;padding:6px">Valor</th><th class="col-pdf"></th></tr></thead>'
        f'<tbody>{linhas}</tbody></table></div>'
    )


def _fmt_ctribnac(c):
    return f'{c[:2]}.{c[2:4]}.{c[4:6]}' if len(c) == 6 else (c or 'sem código')


def _bloco_tipos_servico(dados):
    """Segregação das NFS-e por tipo de serviço (item da LC 116 / código de tributação nacional).
    Pedido do Rafael, 15/10: SÓ no relatório exportado — no app fica escondido (classe so-export,
    que só aparece quando o HTML é aberto fora do sistema, body.standalone)."""
    validas = [n for n in (dados.get('notas_com_retencao') or []) + (dados.get('notas_sem_retencao') or []) if not n.get('cancelada')]
    if not validas:
        return ''

    def tabela(notas, prefixo, cor):
        if not notas:
            return '<div class="emptyok" style="color:var(--ink2)">Nenhuma nota no período.</div>'
        grupos = {}
        for n in notas:
            g = grupos.setdefault(n.get('ctribnac') or '', {'desc': '', 'notas': []})
            g['desc'] = g['desc'] or n.get('xtribnac') or ''
            g['notas'].append(n)
        tot = sum(n['vserv'] for n in notas) or 1
        ordem = sorted(grupos.items(), key=lambda kv: -sum(n['vserv'] for n in kv[1]['notas']))
        html_ = ''
        for i, (cod, g) in enumerate(ordem):
            v = sum(n['vserv'] for n in g['notas'])
            iss = sum(n.get('vissqn') or 0 for n in g['notas'])
            ret = sum(n.get('total_retido') or 0 for n in g['notas'])
            linhas = ''.join(
                f'<tr><td>{_fmt_emissao_nfse(n)}</td><td>NFS-e {_esc(n["nnfse"])}</td><td>{_esc(n["parceiro_nome"])[:40]}</td>'
                f'<td style="text-align:right">R$ {_brl(n["vserv"])}</td><td style="text-align:right">R$ {_brl(n.get("total_retido") or 0)}</td></tr>'
                for n in sorted(g['notas'], key=lambda n: n['emissao']))
            html_ += (
                f'<details class="ts-g"><summary>'
                f'<span class="ts-cod" style="background:{cor}">{_esc(_fmt_ctribnac(cod))}</span>'
                f'<span class="ts-desc">{_esc(g["desc"] or "Sem descrição no XML")}</span>'
                f'<span class="ts-num">{len(g["notas"])} nota(s)</span>'
                f'<span class="ts-num"><b>R$ {_brl(v)}</b> · {v / tot * 100:.1f}%</span>'
                f'<span class="ts-num">ISS R$ {_brl(iss)}</span>'
                f'<span class="ts-num">Retido R$ {_brl(ret)}</span></summary>'
                f'<div class="ts-bar"><i style="width:{max(2, v / tot * 100):.1f}%;background:{cor}"></i></div>'
                f'<table class="ts-t"><thead><tr><th>Emissão</th><th>Nota</th><th>Parceiro</th><th style="text-align:right">Valor</th><th style="text-align:right">Retido</th></tr></thead>'
                f'<tbody>{linhas}</tbody></table></details>')
        return html_

    prest = [n for n in validas if n['papel'] == 'emitida']
    toma = [n for n in validas if n['papel'] == 'recebida']
    return (
        '<div class="so-export">'
        '<h2 class="secao"><span class="dot"></span>Serviços por tipo (item da LC 116)</h2>'
        '<div class="card"><div style="font-size:12px;color:var(--ink2);margin-bottom:10px">Notas autorizadas do período agrupadas pelo '
        '<b>código de tributação nacional</b> (item da lista de serviços da LC 116/2003) informado em cada NFS-e. Clique num tipo para ver as notas.</div>'
        f'<h3><span class="dot" style="background:#1f2a5a"></span>Prestados ({len(prest)} nota(s))</h3>{tabela(prest, "p", "#1f2a5a")}'
        f'<h3 style="margin-top:18px"><span class="dot com"></span>Tomados ({len(toma)} nota(s))</h3>{tabela(toma, "t", "#e8632b")}'
        '</div></div>')


def gerar_painel_nfse_html(dados, empresa_nome=''):
    """Painel único do Download de NFS-e — dashboard (KPIs, donut de
    com/sem retenção, top parceiros) e a lista completa, separada por
    Prestado/Tomado e com/sem retenção, com chave completa e "+" de
    detalhamento de retenção."""
    total = dados['total_notas']
    segs_ret = []
    if dados['qtd_sem_retencao']:
        segs_ret.append(('Sem retenção', dados['qtd_sem_retencao'], '#0ea472'))
    if dados['qtd_com_retencao']:
        segs_ret.append(('Com retenção', dados['qtd_com_retencao'], '#e8632b'))
    arcs_ret = _donut(segs_ret, is_money=False) if segs_ret else ''
    legend_ret = ''.join(
        f'<div class="lg"><span class="dot" style="background:{cor}"></span>{_esc(nome)}<b>{qtd}</b></div>'
        for nome, qtd, cor in segs_ret)

    top = dados['top_parceiros']
    maior = max((g['valor'] for g in top), default=1) or 1
    linhas_top = ''.join(
        f'<div style="margin-bottom:9px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px">'
        f'<span>{_esc(g["nome"])[:38]}</span><span style="color:var(--ink2)">R$ {_brl(g["valor"])} · {g["qtd"]} nota(s)</span></div>'
        f'<div style="height:6px;background:#eef0f6;border-radius:3px"><div style="width:{max(3, g["valor"] / maior * 100):.0f}%;height:100%;background:{_NFSE_CORES[i % len(_NFSE_CORES)]};border-radius:3px"></div></div></div>'
        for i, g in enumerate(top))

    def _doc(n):
        tipo = n.get('parceiro_doc_tipo', '') or ('CNPJ' if len(n.get('parceiro_cnpj', '') or '') == 14 else 'CPF')
        selo = ' <span style="background:#fff1e8;color:#c2410c;border-radius:5px;padding:0 5px;font-weight:700">PF</span>' if tipo == 'CPF' else ''
        return f'{tipo}: {_esc(n["parceiro_cnpj"] or "—")}{selo}' if n.get('parceiro_cnpj') else ''

    def _selo_status(n):
        if n.get('cancelada'):
            return '<span style="display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;background:#fcebeb;color:#c92a2a;font-weight:800;font-size:12px" title="Cancelada">✗</span>'
        return '<span style="display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;background:#eaf3de;color:#3b6d11;font-weight:800;font-size:12px" title="Autorizada">✓</span>'

    def _btn_pdf(n):
        return (f'<td class="col-pdf" style="text-align:center"><button type="button" class="btn-pdf" data-chave="{_esc(n["chave"])}" '
                'title="Abrir o PDF (DANFSe) desta nota — gera na hora se ainda não existir">PDF</button></td>')

    def _obs_html(n):
        obs = n.get('observacoes') or []
        if not obs:
            return ''
        return ''.join(
            f'<div style="margin:6px 0 0 28px;padding:7px 10px;border-radius:8px;font-size:11.5px;'
            + {'alerta': 'background:#fcebeb;color:#791f1f">⚠ ', 'pf': 'background:#fff1e8;color:#9a3412">👤 '}.get(o['nivel'], 'background:#eef3fb;color:#1f2a5a">ℹ ')
            + f'{_esc(o["texto"])}</div>' for o in obs)

    def _marca_obs(n):
        alertas = [o['texto'] for o in (n.get('observacoes') or []) if o['nivel'] == 'alerta']
        if not alertas:
            return ''
        return (f' <span title="{_esc(" ".join(alertas))}" style="display:inline-block;background:#fcebeb;color:#c92a2a;'
                'border-radius:6px;padding:0 6px;font-size:10.5px;font-weight:700;cursor:help">⚠ atenção</span>')

    def _linha_sem(n):
        opacidade = 'opacity:.6' if n.get('cancelada') else ''
        return (f'<tr style="{opacidade}"><td style="text-align:center">{_selo_status(n)}</td>'
                f'<td>{_fmt_emissao_nfse(n)}</td><td>NFS-e {_esc(n["nnfse"])}{_marca_obs(n)}</td>'
                f'<td style="font-family:monospace;font-size:9.5px;word-break:break-all">{_esc(n["chave"])}</td>'
                f'<td>{_esc(n["parceiro_nome"])[:30]}<br><span style="font-size:10px;color:var(--ink2)">{_doc(n)}</span></td>'
                f'<td style="text-align:right;{"text-decoration:line-through" if n.get("cancelada") else ""}">R$ {_brl(n["vserv"])}</td>' + _btn_pdf(n) + '</tr>')

    def _linha_com(n, prefixo, idx):
        det_id = f'ret-{prefixo}-{idx}'
        opacidade = 'opacity:.6' if n.get('cancelada') else ''
        det_rows = ''.join(
            f'<tr><td style="padding:6px 8px 6px 28px">{_esc(r["tributo"])}</td><td style="text-align:right;padding:6px 8px">R$ {_brl(r["valor"])}</td></tr>'
            for r in n['retencoes_detalhe']
        )
        detalhe_html = (
            f'<table style="width:100%;border-collapse:collapse;font-size:12px;background:var(--bg,#f4f6fb);border-radius:8px">'
            f'<tbody>{det_rows}'
            f'<tr style="font-weight:700;border-top:1px solid var(--line)"><td style="padding:6px 8px 6px 28px">Total retido</td>'
            f'<td style="text-align:right;padding:6px 8px">R$ {_brl(n["total_retido"])}</td></tr></tbody></table>'
        ) if det_rows else '<div style="padding:6px 8px 6px 28px;color:#791f1f;font-size:12px">A nota está marcada como retida, mas o XML não traz o valor de nenhuma retenção.</div>'
        detalhe_html += _obs_html(n)
        return (
            f'<tr class="lb-ret" data-alvo="{det_id}" style="cursor:pointer;{opacidade}">'
            f'<td style="text-align:center">{_selo_status(n)}</td>'
            f'<td>{_fmt_emissao_nfse(n)}</td><td>NFS-e {_esc(n["nnfse"])}{_marca_obs(n)}</td>'
            f'<td style="font-family:monospace;font-size:9.5px;word-break:break-all">{_esc(n["chave"])}</td>'
            f'<td>{_esc(n["parceiro_nome"])[:26]}<br><span style="font-size:10px;color:var(--ink2)">{_doc(n)}</span></td>'
            f'<td style="text-align:right;color:#e8632b;font-weight:700;{"text-decoration:line-through" if n.get("cancelada") else ""}">R$ {_brl(n["vserv"])}</td>'
            f'<td style="text-align:center"><span class="btn-mais" id="mais-{det_id}">+</span></td>' + _btn_pdf(n) + '</tr>'
            f'<tr id="{det_id}" class="linha-detalhe" style="display:none"><td colspan="8" style="padding:4px 8px 12px">{detalhe_html}</td></tr>'
        )

    def _rodape_totais(validas, canceladas, n_depois, extra=''):
        vazias = '<td></td>' * n_depois
        linhas = (f'<tr style="font-weight:700;border-top:2px solid var(--navy)"><td colspan="5" style="padding:9px 8px">Total autorizadas ({len(validas)} nota(s)){extra}</td>'
                  f'<td style="text-align:right;padding:9px 8px">R$ {_brl(sum(n["vserv"] for n in validas))}</td>{vazias}</tr>')
        if canceladas:
            linhas += (f'<tr style="color:#c92a2a;font-size:12px"><td colspan="5" style="padding:6px 8px">Total canceladas ({len(canceladas)} nota(s)) — não soma no total acima</td>'
                       f'<td style="text-align:right;padding:6px 8px">R$ {_brl(sum(n["vserv"] for n in canceladas))}</td>{vazias}</tr>')
        return linhas

    def _tabela_sem(notas):
        if not notas:
            return '<div class="emptyok">✓ Nenhuma nota sem retenção.</div>'
        rows = ''.join(_linha_sem(n) for n in notas)
        validas = [n for n in notas if not n.get('cancelada')]
        canceladas = [n for n in notas if n.get('cancelada')]
        return (f'<table style="width:100%;border-collapse:collapse;font-size:12.5px">'
                f'<thead><tr><th style="padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Sit.</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Emissão</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Nota</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Chave de acesso</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Parceiro</th>'
                f'<th style="text-align:right;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Valor</th>'
                f'<th class="col-pdf" style="text-align:center;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">DANFSe</th></tr></thead>'
                f'<tbody>{rows}</tbody>'
                f'<tfoot>{_rodape_totais(validas, canceladas, 1)}</tfoot></table>')

    def _tabela_com(notas, prefixo):
        if not notas:
            return '<div class="emptyok">✓ Nenhuma nota com retenção.</div>'
        rows = ''.join(_linha_com(n, prefixo, i) for i, n in enumerate(notas))
        validas = [n for n in notas if not n.get('cancelada')]
        canceladas = [n for n in notas if n.get('cancelada')]
        retido_str = f' · retido: R$ {_brl(sum(n["total_retido"] for n in validas))}'
        return (f'<table style="width:100%;border-collapse:collapse;font-size:12.5px">'
                f'<thead><tr><th style="padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Sit.</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Emissão</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Nota</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Chave de acesso</th>'
                f'<th style="text-align:left;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Parceiro</th>'
                f'<th style="text-align:right;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Valor</th>'
                f'<th style="text-align:center;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">Retenção</th>'
                f'<th class="col-pdf" style="text-align:center;padding:8px;color:var(--ink2);font-size:9.5px;text-transform:uppercase">DANFSe</th></tr></thead>'
                f'<tbody>{rows}</tbody>'
                f'<tfoot>{_rodape_totais(validas, canceladas, 2, retido_str)}</tfoot></table>')

    pf_ret = [n for n in dados['notas_com_retencao'] if n.get('pf_com_retencao')]
    prestados_com = [n for n in dados['notas_com_retencao'] if n['papel'] == 'emitida' and not n.get('pf_com_retencao')]
    prestados_sem = [n for n in dados['notas_sem_retencao'] if n['papel'] == 'emitida']
    tomados_com = [n for n in dados['notas_com_retencao'] if n['papel'] == 'recebida' and not n.get('pf_com_retencao')]
    tomados_sem = [n for n in dados['notas_sem_retencao'] if n['papel'] == 'recebida']

    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Painel de NFS-e{f" · {_esc(empresa_nome)}" if empresa_nome else ""}</title>
<style>
:root{{--navy:#1f2a5a;--ink:#232a3d;--ink2:#7a8199;--line:#eef0f6;--bg:#f4f6fb}}
*{{box-sizing:border-box}} body{{font-family:'Segoe UI',Arial,sans-serif;margin:0;background:#f4f5fa;color:var(--ink)}}
.hdr{{background:linear-gradient(120deg,#1f2a5a,#2b3a72);color:#fff;padding:18px 24px}}
.card{{background:#fff;border-radius:14px;padding:18px 20px;margin:14px 20px;box-shadow:0 4px 14px rgba(31,42,90,.06)}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:0;margin:0 20px}}
.grid2 .card{{margin:14px 10px}}
h3{{margin:0 0 12px;font-size:14px;display:flex;align-items:center;gap:8px}}
h2.secao{{margin:22px 20px 4px;font-size:16px;color:var(--navy);display:flex;align-items:center;gap:8px}}
.dot{{width:8px;height:8px;border-radius:50%;background:var(--navy);display:inline-block}}
.dot.sem{{background:#0ea472}}.dot.com{{background:#e8632b}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:14px 20px}}
.kpi{{background:#fff;border-radius:14px;padding:16px;text-align:center;box-shadow:0 4px 14px rgba(31,42,90,.06)}}
.kpi b{{display:block;font-size:22px}}.kpi span{{font-size:10.5px;color:var(--ink2)}}
.donut-row{{display:flex;align-items:center;gap:18px}}
.donut{{position:relative;width:170px;height:170px;flex:0 0 auto}}
.donut-seg{{cursor:pointer;transition:opacity .15s,filter .15s}}
.donut:hover .donut-seg:not(:hover){{opacity:.35}}
.donut-seg:hover{{filter:drop-shadow(0 4px 8px rgba(31,42,90,.35))}}
.center{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
.center .big{{font-size:24px;font-weight:800;color:var(--navy)}}.center .sm{{font-size:10px;color:var(--ink2)}}
.legend{{flex:1;display:flex;flex-direction:column;gap:9px}}
.lg{{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--ink);border-radius:9px;padding:6px 8px;margin:0 -8px;transition:transform .15s,box-shadow .15s,background .15s}}
.lg:hover{{transform:translateX(4px);background:#fff;box-shadow:0 6px 16px rgba(31,42,90,.14)}}
.lg .dot{{width:11px;height:11px;border-radius:3px;flex:0 0 auto}}.lg b{{margin-left:auto;font-weight:700}}
td,th{{border-bottom:1px solid var(--line)}}
.emptyok{{color:#0ea472;font-size:12.5px}}
.lb-ret:hover{{background:#faf4f0}}
.btn-mais{{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;
  background:#e8632b;color:#fff;font-weight:800;font-size:13px;transition:transform .2s}}
.btn-mais.aberto{{transform:rotate(45deg)}}
.btn-pdf{{border:1px solid #c9ceea;background:#fff;color:#1f2a5a;border-radius:7px;padding:2px 10px;font-size:11px;font-weight:700;cursor:pointer}}
.btn-pdf:hover{{background:#eef0ff}}
body.standalone .col-pdf{{display:none}}
.so-export{{display:none}} body.standalone .so-export{{display:block}}
.ts-g{{border:1px solid var(--line);border-radius:10px;margin-bottom:8px;padding:0 12px;background:#fff}}
.ts-g summary{{display:flex;align-items:center;gap:12px;padding:10px 0;cursor:pointer;list-style:none;font-size:12.5px}}
.ts-g summary::-webkit-details-marker{{display:none}}
.ts-cod{{color:#fff;font-weight:800;font-size:11px;border-radius:6px;padding:2px 8px;font-family:monospace;flex:0 0 auto}}
.ts-desc{{flex:1;min-width:0}} .ts-num{{white-space:nowrap;color:var(--ink2);font-size:12px}} .ts-num b{{color:var(--ink)}}
.ts-bar{{height:5px;background:#eef0f6;border-radius:3px;margin:-4px 0 8px}} .ts-bar i{{display:block;height:100%;border-radius:3px}}
.ts-t{{width:100%;border-collapse:collapse;font-size:11.5px;margin-bottom:10px}} .ts-t th{{text-align:left;color:var(--ink2);font-size:9.5px;text-transform:uppercase;padding:5px}} .ts-t td{{padding:5px}}
@media print{{ .ts-g{{break-inside:avoid}} }}
.dtip{{position:fixed;pointer-events:none;z-index:9999;background:var(--navy,#1f2a5a);color:#fff;
  font-size:11.5px;font-weight:600;padding:8px 11px;border-radius:9px;box-shadow:0 8px 22px rgba(0,0,0,.28);
  white-space:nowrap;opacity:0;transform:translate(-50%,-115%);transition:opacity .1s;top:0;left:0}}
.dtip b{{display:block;font-size:12.5px;margin-bottom:2px;font-weight:800}}
.dtip.show{{opacity:1}}
.pf-box{{background:linear-gradient(180deg,#fff7ed,#ffedd5);border:1px solid #fdba74}}
.pf-num{{flex:0 0 auto;width:84px;height:84px;border-radius:50%;background:#f97316;color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;box-shadow:0 8px 20px rgba(249,115,22,.35);animation:pfPulse 2.4s ease-in-out infinite}}
.pf-num b{{font-size:28px;line-height:1}}.pf-num span{{font-size:10px;opacity:.9}}
.pf-item{{background:#fff;border-radius:9px;padding:9px 11px;font-size:12px;margin-bottom:8px;opacity:0;animation:pfIn .45s ease forwards}}
.pf-trib{{background:#ffedd5;color:#9a3412;border-radius:6px;padding:1px 8px;font-size:11px;font-weight:700}}
@keyframes pfIn{{from{{opacity:0;transform:translateY(8px)}}to{{opacity:1;transform:none}}}}
@keyframes pfPulse{{0%,100%{{transform:scale(1)}}50%{{transform:scale(1.05)}}}}
</style></head><body>
<div class="hdr"><b>FiscoCont+ · Download de Documentos Fiscais</b><div>Painel de NFS-e{f" · {_esc(empresa_nome)}" if empresa_nome else ""}</div></div>
<div class="kpis">
  <div class="kpi"><b>{total}</b><span>Total de notas</span></div>
  <div class="kpi"><b>R$ {_brl(dados['total_valor'])}</b><span>Valor total</span></div>
  <div class="kpi"><b style="color:#0ea472">{dados['qtd_sem_retencao']}</b><span>Sem retenção</span></div>
  <div class="kpi"><b style="color:#e8632b">{dados['qtd_com_retencao']}</b><span>Com retenção</span></div>
</div>
{f'<div class="card" style="background:#fef3f2;border:1px solid #fecdca"><div style="font-size:12.5px;color:#7a1f1f">⚠ {dados["qtd_canceladas"]} nota(s) cancelada(s) foram baixadas mas ficaram de fora dos totais acima — arquivos salvos com .CANCELADA no nome, pra referência.</div></div>' if dados.get('qtd_canceladas') else ''}
{_bloco_inconsistencias_piscofins(dados.get('inconsistencias_piscofins') or [])}
{_bloco_pf_com_retencao(dados.get('notas_pf_com_retencao') or [])}
{_bloco_outro_cnpj(dados.get('notas_outro_cnpj') or [])}
{_bloco_prestados_tomados(dados)}
<div class="grid2">
  <div class="card"><h3><span class="dot"></span>Com × sem retenção</h3>
    {"<div class='donut-row'><div class='donut'><svg width='170' height='170' viewBox='0 0 180 180'>" + arcs_ret + "</svg><div class='center'><div class='big'>" + str(total) + "</div><div class='sm'>notas</div></div></div><div class='legend'>" + legend_ret + "</div></div>" if segs_ret else "<div style='color:#0ea472;font-size:12.5px'>Nenhuma nota ainda.</div>"}
  </div>
  <div class="card"><h3><span class="dot"></span>Top parceiros por valor</h3>
    {linhas_top if linhas_top else "<div style='color:var(--ink2);font-size:12.5px'>Nenhuma nota ainda.</div>"}
  </div>
</div>

<h2 class="secao"><span class="dot"></span>Serviços Prestados <span style="font-size:12px;color:var(--ink2);font-weight:400">({dados['emitidas']} nota(s))</span></h2>
<div class="card"><h3><span class="dot com"></span>Com retenção <span style="font-size:11px;color:var(--ink2);font-weight:400">(clique numa linha pra ver o detalhamento)</span></h3>{_tabela_com(prestados_com, 'prest')}</div>
{f'<div class="card" style="border:1px solid #fdba74"><h3><span class="dot" style="background:#f97316"></span>Tomador Pessoa Física (CPF) com retenção <span style="font-size:11px;color:var(--ink2);font-weight:400">(separadas · clique numa linha pra ver o detalhamento)</span></h3>{_tabela_com(pf_ret, "pf")}</div>' if pf_ret else ''}
<div class="card"><h3><span class="dot sem"></span>Sem retenção</h3>{_tabela_sem(prestados_sem)}</div>

<h2 class="secao"><span class="dot"></span>Serviços Tomados <span style="font-size:12px;color:var(--ink2);font-weight:400">({dados['recebidas']} nota(s))</span></h2>
<div class="card"><h3><span class="dot com"></span>Com retenção <span style="font-size:11px;color:var(--ink2);font-weight:400">(clique numa linha pra ver o detalhamento)</span></h3>{_tabela_com(tomados_com, 'toma')}</div>
<div class="card"><h3><span class="dot sem"></span>Sem retenção</h3>{_tabela_sem(tomados_sem)}</div>

{_bloco_tipos_servico(dados)}
<script>
document.querySelectorAll('.pf-box .pfcnt').forEach(function(el){{
  var alvo = +el.dataset.alvo, t0 = null;
  function passo(ts){{ if(!t0) t0 = ts; var p = Math.min(1,(ts-t0)/900); el.textContent = Math.round(alvo*(1-Math.pow(1-p,3))); if(p<1) requestAnimationFrame(passo); }}
  requestAnimationFrame(passo);
}});
</script>
<div class="card"><div style="font-size:11.5px;color:var(--ink2)">"Com retenção" considera ISS retido pelo tomador ou intermediário (tpRetISSQN 2/3), PIS/COFINS/CSLL marcados como retidos (tpRetPisCofins 1, 3 a 9 — NT SE/CGNFS-e 007/2026) e IRRF/INSS retidos na fonte. "⚠ atenção" = a situação da nota não bate com os valores do XML. Nota marcada como retida sem nenhum valor de retenção é considerada sem retenção.</div></div>
<script>
(function(){{
  if (window.parent === window) document.body.classList.add('standalone');
  document.querySelectorAll('.btn-pdf').forEach(function(b){{
    b.addEventListener('click', function(ev){{
      ev.stopPropagation();
      window.parent.postMessage({{tipo:'fiscocont-nfse-pdf', chave:b.dataset.chave}}, '*');
    }});
  }});
}})();
document.querySelectorAll('.lb-ret').forEach(function(tr){{
  tr.addEventListener('click', function(){{
    var alvo = document.getElementById(tr.dataset.alvo);
    var btn = document.getElementById('mais-' + tr.dataset.alvo);
    var abrindo = alvo.style.display === 'none';
    alvo.style.display = abrindo ? 'table-row' : 'none';
    btn.classList.toggle('aberto', abrindo);
  }});
}});
</script>
{_COUNT_JS}
</body></html>'''


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
