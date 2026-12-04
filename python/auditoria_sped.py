# -*- coding: utf-8 -*-
"""Auditoria do SPED Fiscal (menu Fiscal) — tributação do ICMS de TODAS as notas: entradas (NF-e) e saídas (NF-e e NFC-e).

Para empresas do Lucro Real e do Presumido (EFD ICMS/IPI). Só lê: nada no SPED é alterado. Cada item recebe:
  LEGENDA      como o produto é tributado em RO pelo NCM: S.T (Anexo VI) · Isento (Anexo I) · Redução de BC (Anexo II) ·
               Diferido (Anexo III) · Suspenso (Anexo V) · Monofásico (combustível) · Tributado
  CONDICIONAL  a exceção/condição da regra (alíquota específica, condição do benefício, etc.)
  RESULTADO    Correto (bate com a regra geral ou com a exceção da CONDICIONAL) · Divergente (não bate com nenhuma)
  APONTAMENTO  o que está errado e o que seria o certo; BASE LEGAL.

Fontes das regras (só texto vigente; revogados e redações anteriores fora):
  S.T          RICMS/RO, Anexo VI, Parte 2 — st_ro_dados.py (consolidado até o decreto indicado em VERSAO)
  Benefícios   RICMS/RO, Anexos I, II, III e V — ricms_ro_benef.py
  Alíquotas    Lei 688/96, art. 27, I (internas) e art. 27-A (Fecoep); Resoluções do Senado 22/89 e 13/12 (interestaduais)
  Entradas     as regras da Análise Tributária (auditoria_tributacao.py): S.T, crédito, alíquota, DIFAL, combustível, cadastro

Itens: entradas pelo C170; saídas pelo C170 quando existe; senão pelo XML da nota (NF-e de emissão própria e NFC-e
normalmente não têm C170). Nota de saída sem C170 e sem XML entra no resumo como "sem itens".
"""
import os
import re
import sys
import json
import html as _h
from collections import Counter, defaultdict
import xml.etree.ElementTree as ET

import auditoria_tributacao as AT
import ricms_ro_benef as BEN

NS = '{http://www.portalfiscal.inf.br/nfe}'
CANC = {'02', '03', '04', '05'}
ORDEM = {'Correto': 0, 'Nota': 0, 'Divergente': 2}
LEGENDAS = ['S.T', 'Tributado', 'Redução de BC', 'Isento', 'Diferido', 'Suspenso', 'Monofásico']
LEG_ANEXO = {'S.T': 'Anexo VI', 'Redução de BC': 'Anexo II', 'Isento': 'Anexo I', 'Diferido': 'Anexo III', 'Suspenso': 'Anexo V'}
# saídas que são venda/transferência de mercadoria (onde a tributação do produto se aplica)
VENDA_FIM = {'101', '102', '103', '104', '105', '106', '109', '110', '111', '112', '113', '114', '115', '116', '117', '118', '119',
             '120', '122', '123', '124', '125', '151', '152', '153', '155', '156', '401', '402', '403', '405', '408', '409',
             '651', '652', '653', '654', '655', '656', '667', '910', '911'}
FIM_ST_SUBST = {'401', '402', '403', '408', '409'}          # saída do substituto (retém)
CST_SEM_DEBITO = {'40', '41', '50', '51', '60', '61', '30'}


def _n(s):
    return AT._n(s)


def _fm(v):
    return AT._fm(v)


def _pc(v):
    return AT._pc(v)


def _br(d):
    d = d or ''
    if len(d) == 8 and d.isdigit():
        return f'{d[:2]}/{d[2:4]}/{d[4:]}'
    if len(d) >= 10 and d[4] == '-':
        return f'{d[8:10]}/{d[5:7]}/{d[:4]}'
    return d


def _aaaammdd(d):
    d = d or ''
    if len(d) == 8 and d.isdigit():
        return d[4:] + d[2:4] + d[:2]
    if len(d) >= 10 and d[4] == '-':
        return d[:4] + d[5:7] + d[8:10]
    return ''


# ------------------------------------------------------------------ legenda (como o NCM é tributado em RO)
_ST = None


def _st():
    global _ST
    if _ST is None:
        lista, rev, mod = AT._tabela_st()
        _ST = (lista, rev, getattr(mod, 'VERSAO', ''))
    return _ST


def _benef(ncm, data8):
    """Benefício vigente para o NCM na data (aaaammdd): a regra de prefixo mais longo."""
    best, tam = None, 0
    for r in BEN.REGRAS:
        if r.get('ate') and data8 and data8 > r['ate']:
            continue
        if r.get('so_importacao'):          # só importação do exterior: não vale para compra/venda no país
            continue
        for p in r.get('ncm') or []:
            if ncm.startswith(p) and len(p) > tam:
                best, tam = r, len(p)
    return best


# posições de NCM que a tabela da S.T cita inteiras, mas que reúnem produtos de vários tipos — ex.: 2106.90 está na Tabela IV
# (bebidas energéticas e hidroeletrolíticas), mas também é gelatina, pó para sobremesa, complemento alimentar…: só com o CEST
from st_entrada_ro import AMPLOS      # posições amplas da lista da ST (2106.90, 2106, 1806, 1901, 2207): só com o CEST


def _escala(cest):
    import st_ro_escala as E
    return cest in E.CEST


def _st_item(ncm, cest):
    """(regra S.T, por_cest_so) — mesma regra do Corretor (st_entrada_ro.produto_st): nas tabelas de produto específico
    (bebidas, cigarros, cimento, pneus, alimentos, higiene, sorvetes, tintas, combustíveis e lâmpadas) basta o NCM; nas de SEGMENTO
    (II autopeças, XI construção, XIII elétricos, XIV medicamentos, XXIV/XXV veículos) e no plástico (cap. 39) o mesmo NCM serve a
    produtos fora do segmento, então só é S.T quando o item traz o CEST da tabela. Sem CEST, devolve a regra em por_cest_so
    para a CONDICIONAL."""
    import st_entrada_ro as SE
    r, _mot = SE.produto_st(ncm, cest)
    if r and _mot.startswith('NCM') and any(ncm.startswith(p) and p in AMPLOS for p in r['ncm']):
        return None, r                  # NCM amplo (ex.: 2106.90 = preparações alimentícias diversas): só com o CEST
    if r:
        return r, None
    lista, _rev, _v = _st()
    m = AT._melhor(ncm, lista)
    if m and m['tab'] in ('VII', 'X'):  # combustíveis/lubrificantes e lâmpadas: o NCM já define o produto (o monofásico é tratado antes)
        return m, None
    return None, m


_APLICACAO = re.compile(r'para (o |a |os |as )?(uso|utiliza|aproveitamento|emprego|fins|tratamento|atendimento|prestação|produção|enfrentamento|'
                        r'fracionamento|diagnóstico)|destinad|utilizad[oa]s? (no|na|em|exclusivamente)|empregad|aplicad|industriais|agrícolas|'
                        r'Convênio ICMS 52/91|efetuad[oa]s? pel|realizad[oa]s? (pel|por|no âmbito|n[oa]s? )', re.I)


def _benef_direto(r):
    """O benefício vale para QUALQUER produto com o NCM (o NCM define o produto)? Senão — depende do destinatário, da
    aplicação/segmento (ex.: máquinas industriais do Conv. 52/91, energia solar, hospitais) ou de condição fora da nota —, o
    produto fica "Tributado" e o benefício vai para a CONDICIONAL (vale como exceção)."""
    if r.get('anexo') == 'I' and 'Tabela' in (r.get('desc') or ''):      # isenção por lista descritiva: o NCM sozinho não basta
        return False
    return not r.get('condicionado') and not _APLICACAO.search(r.get('desc') or '') and len(r.get('ncm') or []) <= 30


def legenda(ncm, data8, dt_ini, cest=''):
    """(legenda, condicional, base_legal, info)  info = {'st': regra, 'benef': regra, 'aliq': (a, rot, disp, ver)}"""
    lista, rev, _v = _st()
    info = {}
    cond = []
    if not ncm:
        return 'Tributado', 'Produto sem NCM no cadastro (0200): não dá para classificar', 'Guia Prático da EFD, registro 0200', info
    a = AT._aliq_interna(ncm, dt_ini)
    info['aliq'] = a
    if a[1] != 'demais produtos':
        cond.append(f'Alíquota interna {_pc(a[0])} ({a[2]})' + (f' — {a[3]}' if a[3] else ''))
    if ncm.startswith(AT.COMB_MONO):
        return 'Monofásico', 'Combustível no ICMS monofásico: CST 61 nas operações seguintes', 'LC 192/2022; Convênios ICMS 199/2022 e 15/2023', info
    m, so_cest = _st_item(ncm, cest)
    if so_cest:
        info['st_cest'] = so_cest
        seg = AT._tabela_st()[2].TABELAS.get(so_cest['tab'], {}).get('nome', '') if hasattr(AT._tabela_st()[2], 'TABELAS') else ''
        cond.insert(0, f"O NCM também está na S.T de RO (Tabela {so_cest['tab']}{(' – ' + seg) if seg else ''}, CEST {so_cest['cest']}), mas só "
                       f"é S.T quando o produto é desse segmento e vem com o CEST {so_cest['cest']}; sem o CEST, é tributado")
    if m:
        info['st'] = m
        if m['tab'] in ('III', 'IV'):
            cond.insert(0, 'Saída interna do substituído: CFOP 5405, CST 060, sem débito de ICMS próprio')
        if _escala(m['cest']):
            cond.append('Se fabricado em escala industrial não relevante (Anexo VI, Parte 4, Tabela I; art. 34), a nota interestadual vem '
                        'sem ST e o ICMS-ST é da empresa, lançado na entrada no Estado (art. 11, V e § 7º)')
        base = f"RICMS/RO, Anexo VI, Parte 2, Tabela {m['tab']} (CEST {m['cest']})"
        return 'S.T', ' · '.join(cond), base, info
    b = _benef(ncm, data8)
    if b and not _benef_direto(b):
        info['benef_cond'] = b
        tipo = {'I': 'isento', 'II': 'com redução de base', 'III': 'com diferimento', 'V': 'com suspensão'}[b['anexo']]
        cond.insert(0, f"Pode ser {tipo} pelo Anexo {b['anexo']}, Parte {b['parte']}, item {b['item']}, só nesta situação: "
                       + ((b.get('desc') or '')[:220] + ('…' if len(b.get('desc') or '') > 220 else ''))
                       + (f" (carga {_pc(b['carga'])})" if b.get('carga') else '')
                       + (f" · válido até {b['ate'][6:]}/{b['ate'][4:6]}/{b['ate'][:4]}" if b.get('ate') else ''))
        b = None
    if b:
        info['benef'] = b
        leg = {'I': 'Isento', 'II': 'Redução de BC', 'III': 'Diferido', 'V': 'Suspenso'}[b['anexo']]
        c = b.get('condicao') or ''
        c = (c[:200] + '…') if len(c) > 200 else c
        if b.get('carga'):
            c = f"carga tributária de {_pc(b['carga'])} · {c}"
        elif b.get('reducao'):
            c = f"redução de {_pc(b['reducao'])} da base · {c}"
        if b.get('ate'):
            c += f" · válido até {_br(b['ate'][6:] + b['ate'][4:6] + b['ate'][:4])}"
        cond.insert(0, c)
        base = f"RICMS/RO, Anexo {b['anexo']}, Parte {b['parte']}, item {b['item']}"
        return leg, ' · '.join(x for x in cond if x), base, info
    mr = None if any(ncm.startswith(p) for p in AMPLOS) else AT._melhor(ncm, rev)
    if mr:
        info['st_rev'] = mr
        cond.append(f"Saiu da S.T de RO{(' em ' + mr['revogado_em']) if mr.get('revogado_em') else ''} (Tabela {mr['tab']}, CEST {mr['cest']})")
    return 'Tributado', ' · '.join(cond), f'Lei 688/96, {a[2]}', info


# ------------------------------------------------------------------ leitura: SPED (entradas e saídas) + XMLs
def ler_sped(texto):
    """emp, notas, itens  (itens só do C170; nota sem C170 fica com 'tem_item' False e os C190)"""
    linhas = texto.split('\n')
    cut = next((i for i, l in enumerate(linhas) if l.startswith('|9999|')), None)
    if cut is not None:
        linhas = linhas[:cut + 1]
    emp, p0200, p0150 = {}, {}, {}
    notas, itens = [], []
    nota = None
    for l in linhas:
        c = l.rstrip('\r').split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r == '0000':
            emp = {'nome': c[6] if len(c) > 6 else '', 'cnpj': c[7] if len(c) > 7 else '', 'dt_ini': c[4], 'dt_fin': c[5],
                   'uf': c[9] if len(c) > 9 else '', 'ie': c[10] if len(c) > 10 else ''}
        elif r == '0150':
            p0150[c[2]] = {'nome': c[3], 'cnpj': c[5] or c[6], 'mun': c[8] if len(c) > 8 else ''}
        elif r == '0200':
            p0200[c[2]] = {'desc': c[3], 'tipo': c[7] if len(c) > 7 else '', 'ncm': re.sub(r'\D', '', c[8] if len(c) > 8 else ''),
                           'cest': c[13] if len(c) > 13 else ''}
        elif r == 'C100':
            nota = None
            if c[6] in CANC or c[5] not in ('55', '65'):
                continue
            part = p0150.get(c[4], {})
            ch = c[9] or ''
            nota = {'idx': len(notas), 'es': 'E' if c[2] == '0' else 'S', 'emissao': c[3], 'mod': c[5], 'num': c[8], 'ser': c[7],
                    'chave': ch, 'dt': c[10], 'dt_es': c[11], 'part': part.get('nome', ''), 'part_doc': part.get('cnpj', ''),
                    'uf': AT.UF_IBGE.get((part.get('mun') or '')[:2], ''), 'vl': _n(c[12]), 'tem_item': False, 'c190': [], 'c197': []}
            notas.append(nota)
        elif nota is None:
            continue
        elif r == 'C170':
            nota['tem_item'] = True
            p = p0200.get(c[3], {})
            itens.append(dict(nota_idx=nota['idx'], item=c[2], cod=c[3], desc=p.get('desc') or c[4], ncm=p.get('ncm', ''),
                              cest=p.get('cest', ''), tipo=p.get('tipo', ''), cst=(c[10] or '').zfill(3), cfop=c[11], vl=_n(c[7]) - _n(c[8]),
                              bc=_n(c[13]), aliq=_n(c[14]), icms=_n(c[15]), bcst=_n(c[16]), st=_n(c[18]), fonte='SPED',
                              ipi=_n(c[24]) if len(c) > 24 else 0.0, cstpis=c[25] if len(c) > 25 else '',
                              vpis=_n(c[30]) if len(c) > 30 else 0.0, vcof=_n(c[36]) if len(c) > 36 else 0.0, nat=c[12],
                              num_item=c[2], sem_item=False))
        elif r == 'C190':
            nota['c190'].append({'cst': c[2], 'cfop': c[3], 'aliq': _n(c[4]), 'vl': _n(c[5]), 'bc': _n(c[6]), 'icms': _n(c[7])})
        elif r == 'C197':
            nota['c197'].append(c[2])
    return emp, notas, itens


def _t(el, path):
    x = el.find(path) if el is not None else None
    return (x.text or '').strip() if x is not None and x.text else ''


def ler_xml(txt):
    """Nota (NF-e/NFC-e) com os itens e o ICMS de cada item, ou None."""
    try:
        root = ET.fromstring(txt.encode('utf-8') if isinstance(txt, str) else txt)
    except ET.ParseError:
        return None
    inf = root.find(f'.//{NS}infNFe')
    if inf is None:
        return None
    ide, emit, dest = inf.find(f'{NS}ide'), inf.find(f'{NS}emit'), inf.find(f'{NS}dest')
    chave = (inf.get('Id') or '')[3:]
    doc = {'chave': chave, 'mod': _t(ide, f'{NS}mod'), 'num': _t(ide, f'{NS}nNF'), 'ser': _t(ide, f'{NS}serie'),
           'data': (_t(ide, f'{NS}dhEmi') or _t(ide, f'{NS}dEmi'))[:10], 'tp': _t(ide, f'{NS}tpNF'),
           'emit': _t(emit, f'{NS}CNPJ') or _t(emit, f'{NS}CPF'), 'dest_nome': _t(dest, f'{NS}xNome'),
           'dest_doc': _t(dest, f'{NS}CNPJ') or _t(dest, f'{NS}CPF'), 'dest_uf': _t(dest, f'{NS}enderDest/{NS}UF'),
           'ind_ie': _t(dest, f'{NS}indIEDest'), 'itens': [],
           'inf_cpl': _t(inf.find(f'{NS}infAdic'), f'{NS}infCpl')}
    for det in inf.findall(f'{NS}det'):
        p = det.find(f'{NS}prod')
        g = det.find(f'{NS}imposto/{NS}ICMS')
        ic = list(g)[0] if g is not None and len(g) else None
        cst = _t(ic, f'{NS}CST') or _t(ic, f'{NS}CSOSN')
        doc['itens'].append({'item': det.get('nItem') or '', 'cod': _t(p, f'{NS}cProd'), 'desc': _t(p, f'{NS}xProd'),
                             'ncm': _t(p, f'{NS}NCM'), 'cest': _t(p, f'{NS}CEST'), 'cfop': _t(p, f'{NS}CFOP'),
                             'vl': _n(_t(p, f'{NS}vProd')) - _n(_t(p, f'{NS}vDesc')),
                             'cst': (_t(ic, f'{NS}orig') or '0') + cst if cst else '', 'csosn': len(cst) == 3,
                             'bc': _n(_t(ic, f'{NS}vBC')), 'aliq': _n(_t(ic, f'{NS}pICMS')), 'icms': _n(_t(ic, f'{NS}vICMS')),
                             'pred': _n(_t(ic, f'{NS}pRedBC')), 'st': _n(_t(ic, f'{NS}vICMSST')), 'cbenef': _t(p, f'{NS}cBenef'),
                             'ind_escala': _t(p, f'{NS}indEscala'), 'cnpj_fab': _t(p, f'{NS}CNPJFab')})
    return doc


def ler_xmls(caminhos):
    from fiscal_core import coletar_xmls, _read_text
    docs, lidos, erros = {}, 0, 0
    for c in coletar_xmls(caminhos or []):
        try:
            d = ler_xml(_read_text(c))
        except Exception:
            d = None
        if not d or not d['chave']:
            erros += 1 if d is None else 0
            continue
        lidos += 1
        docs[d['chave']] = d
    return docs, lidos, erros


# ------------------------------------------------------------------ regras das saídas
def _auditar_saida(it, nota, dt_ini, leg, info):
    """[(resultado, tema, texto, base, impacto)]  impacto > 0: ICMS a menor (risco); < 0: ICMS pago a mais."""
    ach = []
    cf, cst = it['cfop'] or '', (it['cst'] or '').zfill(3)
    fim, cst2, orig = cf[1:], cst[-2:], cst[:1]
    if it.get('csosn'):
        return []
    venda = fim in VENDA_FIM
    interna, inter = cf[:1] == '5', cf[:1] == '6'
    # conta do ICMS
    if it['bc'] > 0 and it['aliq'] > 0 and abs(round(it['bc'] * it['aliq'] / 100, 2) - it['icms']) > 0.05:
        ach.append(('Divergente', 'Cálculo', f"ICMS do item ({_fm(it['icms'])}) diferente de base × alíquota ({_fm(it['bc'] * it['aliq'] / 100)})",
                    'Guia Prático da EFD ICMS/IPI, registro C170', round(it['bc'] * it['aliq'] / 100 - it['icms'], 2)))
    if not venda:
        return ach
    a_int = info.get('aliq') or AT._aliq_interna(it['ncm'] or '', dt_ini)
    # combustível monofásico
    if leg == 'Monofásico':
        if cst2 not in ('61', '60', '02', '15', '53'):
            ach.append(('Divergente', 'Combustível', f'Combustível com CST {cst}: no ICMS monofásico a saída usa CST 61',
                        'LC 192/2022; Convênios ICMS 199/2022 e 15/2023', 0.0))
        return ach
    # ---- produto da S.T de RO
    if leg == 'S.T' and interna:
        tab = f"Tabela {info['st']['tab']}, CEST {info['st']['cest']}"
        if fim in FIM_ST_SUBST or cst2 in ('10', '70'):
            if it['st'] <= 0 and cst2 in ('10', '70'):
                ach.append(('Divergente', 'S.T sem retenção', f'Saída como substituto (CST {cst}) sem ICMS-ST retido no item: com CST {cst} o item '
                            'tem que trazer a base e o ICMS-ST retido', f'RICMS/RO, Anexo VI ({tab})', 0.0))
        elif it['icms'] > 0:
            ach.append(('Divergente', 'S.T saiu com ICMS próprio', f"Produto da S.T de RO ({tab}) saiu com CST {cst} e ICMS próprio de R$ {_fm(it['icms'])}: "
                        f'na saída do substituído o certo é CFOP 5405 e CST {orig}60, sem débito (o ICMS já foi pago na entrada).',
                        f'RICMS/RO, Anexo VI, Parte 2 ({tab})', -it['icms']))
        elif cst2 not in ('60', '61', '30', '40', '41'):
            ach.append(('Divergente', 'CST da S.T', f'Produto da S.T de RO ({tab}) saiu sem débito, mas com CST {cst}: o certo é CST {orig}60',
                        f'RICMS/RO, Anexo VI, Parte 2 ({tab})', 0.0))
        elif fim not in ('405', '656', '667') and cst2 == '60':
            ach.append(('Divergente', 'CFOP da S.T', f'Produto da S.T com CST {cst} saiu com CFOP {cf}: o CFOP da saída do substituído é 5405',
                        'Convênio s/nº de 1970 (Tabela de CFOP); RICMS/RO, Anexo VI', 0.0))
        return ach
    bc_ = info.get('benef_cond')
    if bc_ and leg == 'Tributado':
        esp = {'I': ('40', '41'), 'II': ('20', '70'), 'III': ('51',), 'V': ('50',)}[bc_['anexo']]
        if cst2 in esp:
            return [('Nota', '', f"Saiu com o benefício (CST {cst}): vale se a operação é a da CONDICIONAL.", '', 0.0)]
    if info.get('st_cest') and interna and (cst2 == '60' or fim == '405') and it['icms'] <= 0:
        return [('Nota', '', 'Saiu como S.T: vale se o produto é do segmento da tabela (informe o CEST no cadastro).', '', 0.0)]
    # ---- produto fora da S.T saindo como S.T
    if interna and (cst2 == '60' or fim == '405') and leg != 'S.T':
        vr = round(it['vl'] * a_int[0] / 100, 2)
        rv = info.get('st_rev')
        quando = f" (saiu da S.T{(' em ' + rv['revogado_em']) if rv and rv.get('revogado_em') else ''}, Tabela {rv['tab']})" if rv else ''
        ach.append(('Divergente', 'Saída sem débito fora da S.T', f"NCM {it['ncm'] or '(vazio)'} não está na S.T de RO{quando}, mas saiu como S.T "
                    f"(CST {cst} / CFOP {cf}) sem débito: o certo é CFOP 5102, CST {orig}00 e alíquota de {_pc(a_int[0])} (≈ R$ {_fm(vr)} de débito).",
                    'RICMS/RO, Anexo VI, Parte 2; Lei 688/96, art. 27', vr))
        return ach
    # ---- benefícios: a nota bate com a regra geral OU com a exceção (benefício) → Correto; com nenhuma → Divergente.
    # Quando o benefício depende de condição fora da nota (destinatário, programa, termo), a CONDICIONAL mostra a condição.
    b = info.get('benef')
    if b and b.get('operacoes') == 'internas' and inter:
        b = None                            # benefício só para operação interna: na interestadual vale a regra geral
        leg = 'Tributado'
    if leg == 'Isento':
        base_b = f"RICMS/RO, Anexo I, Parte {b['parte']}, item {b['item']}"
        if it['icms'] > 0 and not b.get('condicionado'):
            ach.append(('Divergente', 'Isento saiu tributado', f"Produto isento no Anexo I (item {b['item']}) saiu com ICMS de R$ {_fm(it['icms'])}: "
                        f'o certo é CST {orig}40, sem débito.', base_b, -it['icms']))
        elif it['icms'] > 0:
            ach.append(('Nota', '', 'Saiu tributado: a isenção só vale quando a operação cumpre a condição da CONDICIONAL.', base_b, 0.0))
        elif b.get('condicionado'):
            ach.append(('Nota', '', 'Saiu isento: vale se a operação cumpre a condição da CONDICIONAL.', base_b, 0.0))
        return ach
    if leg == 'Redução de BC':
        base_b = f"RICMS/RO, Anexo II, Parte {b['parte']}, item {b['item']}"
        if cst2 == '00' and it['icms'] > 0 and not b.get('condicionado'):
            dif = round(-(it['icms'] - it['vl'] * b['carga'] / 100), 2) if b.get('carga') else 0.0
            ach.append(('Divergente', 'Redução não aplicada', f"Produto com redução de base no Anexo II (item {b['item']}) saiu com a base cheia "
                        f"(CST {cst}): o certo é CST {orig}20" + (f", carga de {_pc(b['carga'])}" if b.get('carga') else '') + '.', base_b, dif))
        elif cst2 in ('20', '70') and b.get('carga') and it['vl'] > 0 and it['icms'] > 0:
            ef = it['icms'] / it['vl'] * 100
            if abs(ef - b['carga']) > 0.3:
                dif = round(it['vl'] * (b['carga'] - ef) / 100, 2)
                ach.append(('Divergente', 'Carga da redução', f"Carga efetiva de {_pc(round(ef, 2))} (ICMS ÷ valor do item); a redução do item {b['item']} "
                            f"leva a carga a {_pc(b['carga'])}" + (f' (débito a menor ≈ R$ {_fm(dif)})' if dif > 0 else f' (débito a mais ≈ R$ {_fm(-dif)})')
                            + '.', base_b, dif))
        return ach
    if leg in ('Diferido', 'Suspenso'):
        esp = '51' if leg == 'Diferido' else '50'
        if cst2 != esp and it['icms'] > 0 and not b.get('condicionado'):
            ach.append(('Divergente', f'{leg} saiu tributado', f"Produto com {leg.lower()} no Anexo {b['anexo']} (item {b['item']}) saiu com ICMS "
                        f"(CST {cst}): o certo é CST {orig}{esp}.", f"RICMS/RO, Anexo {b['anexo']}, Parte {b['parte']}, item {b['item']}", -it['icms']))
        return ach
    # ---- tributado
    if interna:
        if cst2 in CST_SEM_DEBITO and it['icms'] <= 0:
            vr = round(it['vl'] * a_int[0] / 100, 2)
            ach.append(('Divergente', 'Saída sem débito sem benefício', f"Saiu sem débito (CST {cst}), mas o NCM {it['ncm']} não tem isenção, redução, "
                        f"diferimento, suspensão nem S.T em RO: o certo é CST {orig}00 a {_pc(a_int[0])} (≈ R$ {_fm(vr)} de débito).",
                        f"Lei 688/96, {a_int[2]}", vr))
        elif cst2 == '20' and not b:
            ach.append(('Divergente', 'Redução sem previsão', f"Saiu com redução de base (CST {cst}), mas o NCM {it['ncm']} não tem redução no Anexo II: "
                        f"o certo é CST {orig}00 com a base cheia a {_pc(a_int[0])}.", 'RICMS/RO, Anexo II; Lei 688/96, art. 27', 0.0))
        elif cst2 == '00' and it['aliq'] > 0 and abs(it['aliq'] - a_int[0]) > 0.009 and not (
                'Fecoep' in str(a_int[1]) and abs(it['aliq'] - (a_int[0] - 2)) < 0.01):     # Fecoep (2%) destacado à parte (pFCP)
            geral = AT._aliq_interna('99999999', dt_ini)[0]
            if a_int[3] and abs(it['aliq'] - geral) < 0.01:
                ach.append(('Nota', '', f"Saiu a {_pc(it['aliq'])} (alíquota geral): {a_int[3]}.", f'Lei 688/96, {a_int[2]}', 0.0))
            else:
                dif = round(it['bc'] * (a_int[0] - it['aliq']) / 100, 2)
                ach.append(('Divergente', 'Alíquota interna', f"Saiu a {_pc(it['aliq'])}; para {a_int[1]} a alíquota interna é {_pc(a_int[0])}"
                            + (f' (débito a menor ≈ R$ {_fm(dif)})' if dif > 0 else f' (débito a mais ≈ R$ {_fm(-dif)})') + '.',
                            f'Lei 688/96, {a_int[2]}', dif))
    elif inter and it['aliq'] > 0:
        esp = 4.0 if orig in AT.ORIGEM_IMPORTADA else 12.0
        if abs(it['aliq'] - esp) > 0.009:
            dif = round(it['bc'] * (esp - it['aliq']) / 100, 2)
            ach.append(('Divergente', 'Alíquota interestadual', f"Saída de RO para outro estado a {_pc(it['aliq'])} com origem {orig}: o certo é {_pc(esp)}"
                        + (' (produto importado: origem 1, 2, 3 ou 8)' if esp == 4.0 else ' (produto nacional)') + '.',
                        'Resoluções do Senado 22/1989 e 13/2012', dif))
    return ach


# ------------------------------------------------------------------ análise
def analisar(texto, xml_caminhos=None):
    emp, notas, itens = ler_sped(texto)
    dt_ini = emp.get('dt_ini', '')
    st_lista, st_rev, st_ver = _st()
    xmls, lidos, erros_xml = ler_xmls(xml_caminhos) if xml_caminhos else ({}, 0, 0)
    por_nota = defaultdict(list)
    for it in itens:
        por_nota[it['nota_idx']].append(it)
    linhas = []
    sem_itens = []
    simples = 0
    for n in notas:
        its = por_nota.get(n['idx'], [])
        fonte = 'SPED'
        if its and n['chave'] in xmls:
            # o CEST costuma não estar no 0200: pega o do XML (mesmo item ou mesmo código/NCM)
            dx = xmls[n['chave']]['itens']
            por_n = {str(int(x['item'])) if str(x['item']).isdigit() else x['item']: x for x in dx}
            for it in its:
                if not it.get('cest'):
                    x = por_n.get(str(int(it['item'])) if str(it['item']).isdigit() else it['item'])
                    if not x or re.sub(r'\D', '', x.get('ncm') or '') != re.sub(r'\D', '', it.get('ncm') or ''):
                        x = next((y for y in dx if re.sub(r'\D', '', y.get('ncm') or '') == re.sub(r'\D', '', it.get('ncm') or '') and y.get('cest')), None)
                    if x and x.get('cest'):
                        it['cest'] = x['cest']
            # escala industrial não relevante: indEscala = N no item, ou a declaração do art. 34, § 8º, nas informações complementares
            cpl = (xmls[n['chave']].get('inf_cpl') or '').lower()
            for it in its:
                x = por_n.get(str(int(it['item'])) if str(it['item']).isdigit() else it['item'])
                if (x and (x.get('ind_escala') or '').upper() == 'N') or 'escala industrial não relevante' in cpl or 'escala industrial nao relevante' in cpl:
                    it['escala_nr'] = (x or {}).get('cnpj_fab') or True
        if not its and n['es'] == 'S':
            d = xmls.get(n['chave'])
            if d:
                fonte = 'XML'
                its = [dict(x, nota_idx=n['idx'], tipo='', sem_item=False, fonte='XML') for x in d['itens']]
                if not n['uf'] and d.get('dest_uf'):
                    n['uf'] = d['dest_uf']
        if not its:
            sem_itens.append({'es': n['es'], 'mod': n['mod'], 'num': n['num'], 'data': _br(n['dt']), 'chave': n['chave'], 'vl': n['vl']})
            continue
        data8 = _aaaammdd(n['dt']) or _aaaammdd(dt_ini)
        for it in its:
            ncm = re.sub(r'\D', '', it.get('ncm') or '')
            leg, cond, base_leg, info = legenda(ncm, data8, dt_ini, it.get('cest') or '')
            if n['es'] == 'E':
                st_it = [info['st']] if info.get('st') else []
                aj = AT._auditar(dict(it, ncm=ncm, cst=it['cst']), n, dt_ini, st_it, st_rev)
                if info.get('st_cest'):         # segmento só pelo CEST: entrar com ou sem ST bate com a regra ou com a exceção
                    aj = [a for a in aj if a[1] != 'ICMS-ST']
                if it.get('escala_nr') and info.get('st') and _escala(info['st']['cest']):
                    fab = f" (fabricante CNPJ {it['escala_nr']})" if isinstance(it['escala_nr'], str) else ''
                    aj = [a for a in aj if not (a[1] == 'ICMS-ST' and 'sem ST na nota' in a[2])]
                    aj.append(('Nota', '', f'Fabricado em escala industrial não relevante{fab}: o fornecedor não retém a ST (Anexo VI, art. 11, V); '
                                           'o ICMS-ST é da empresa, lançado na entrada no Estado (art. 11, § 7º, I).', ''))
                ach = []
                geral = AT._aliq_interna('99999999', dt_ini)[0]
                for s, tema, txt, base in aj:
                    if s == 'Info':
                        continue
                    if s == 'Verificar':
                        # o que depende de condição fora da nota vira observação (CONDICIONAL); o resto é divergência
                        a_i = info.get('aliq') or (0, '', '', None)
                        if tema == 'Crédito ICMS' and 'CIAP' in txt:
                            s = 'Nota'
                        elif tema == 'Alíquota' and (info.get('benef') or (a_i[3] and abs((it.get('aliq') or 0) - geral) < 0.01)):
                            s = 'Nota'
                        elif tema == 'Alíquota' and 'Fecoep' in str(a_i[1]) and abs((it.get('aliq') or 0) - (a_i[0] - 2)) < 0.01:
                            continue        # alíquota sem os 2% do Fecoep: o Fecoep vai destacado à parte na nota (pFCP)
                        else:
                            s = 'Divergente'
                    imp = it['icms'] if (s == 'Divergente' and tema == 'Crédito ICMS') else 0.0
                    ach.append((s, tema, txt, base, imp))
            else:
                ach = _auditar_saida(dict(it, ncm=ncm), n, dt_ini, leg, info)
                if it.get('csosn'):
                    simples += 1
            notas_c = [a[2] for a in ach if a[0] == 'Nota']
            ach = [a for a in ach if a[0] != 'Nota']
            res = 'Divergente' if any(a[0] == 'Divergente' for a in ach) else 'Correto'
            pior = [a for a in ach if a[0] == 'Divergente']
            if notas_c:
                cond = ' · '.join(x for x in [cond] + notas_c if x)
            linhas.append({
                'es': n['es'], 'mod': n['mod'], 'nf': n['num'], 'serie': n['ser'], 'data': _br(n['dt']), 'chave': n['chave'],
                'part': n['part'], 'uf': n['uf'], 'item': it.get('item') or it.get('num_item') or '', 'cod': it.get('cod') or '',
                'desc': it.get('desc') or '', 'ncm': ncm, 'cst': (it.get('cst') or '').zfill(3) if it.get('cst') else '', 'cfop': it.get('cfop') or '',
                'vl': round(it.get('vl') or 0, 2), 'bc': round(it.get('bc') or 0, 2), 'aliq': it.get('aliq') or 0, 'icms': round(it.get('icms') or 0, 2),
                'st': round(it.get('st') or 0, 2), 'legenda': leg, 'cond': cond, 'res': res,
                'tema': pior[0][1] if pior else '', 'apont': ' | '.join(a[2] for a in pior) if pior else '',
                'base': ' | '.join(dict.fromkeys(a[3] for a in pior)) if pior else base_leg,
                'impacto': round(sum(a[4] for a in ach if a[0] != 'Correto'), 2), 'fonte': it.get('fonte') or fonte})
    return resumir(emp, linhas, sem_itens, simples, st_ver, lidos, erros_xml)


def resumir(emp, linhas, sem_itens, simples, st_ver, lidos, erros_xml):
    res_c = Counter(l['res'] for l in linhas)
    leg_c = Counter(l['legenda'] for l in linhas)
    tipos = defaultdict(lambda: [0, 0.0])
    for l in linhas:
        if l['res'] == 'Divergente':
            tipos[l['tema']][0] += 1
            tipos[l['tema']][1] += max(l['impacto'], 0)
    es = {k: {'Correto': 0, 'Divergente': 0} for k in ('E', 'S')}
    for l in linhas:
        es[l['es']][l['res']] += 1
    prod = defaultdict(lambda: {'q': 0, 'r': 0.0, 'desc': '', 'ncm': '', 'es': set()})
    for l in linhas:
        if l['res'] == 'Divergente':
            k = (l['cod'] or l['desc'], l['ncm'])
            p = prod[k]
            p['q'] += 1
            p['r'] += max(l['impacto'], 0)
            p['desc'], p['ncm'] = l['desc'], l['ncm']
            p['es'].add(l['es'])
    top = sorted(([v['desc'], v['ncm'], v['q'], round(v['r'], 2), ''.join(sorted(v['es']))] for v in prod.values()), key=lambda x: (-x[2], -x[3]))[:8]
    risco = round(sum(l['impacto'] for l in linhas if l['res'] != 'Correto' and l['impacto'] > 0), 2)
    amais = round(-sum(l['impacto'] for l in linhas if l['res'] != 'Correto' and l['impacto'] < 0), 2)
    return {
        'empresa': emp.get('nome', ''), 'cnpj': emp.get('cnpj', ''), 'ie': emp.get('ie', ''),
        'periodo': f"{_br(emp.get('dt_ini'))} a {_br(emp.get('dt_fin'))}", 'dt_ini': emp.get('dt_ini', ''),
        'versao_st': st_ver, 'versao_benef': BEN.VERSAO, 'benef_carregado': BEN.CARREGADO,
        'itens': len(linhas), 'entradas': sum(1 for l in linhas if l['es'] == 'E'), 'saidas': sum(1 for l in linhas if l['es'] == 'S'),
        'resultado': {k: res_c.get(k, 0) for k in ('Correto', 'Divergente')},
        'legendas': [[k, leg_c[k]] for k in LEGENDAS if leg_c.get(k)],
        'tipos': sorted([[k, v[0], round(v[1], 2)] for k, v in tipos.items()], key=lambda x: -x[1]),
        'risco': risco, 'pago_a_mais': amais, 'sem_itens': sem_itens, 'simples': simples, 'por_es': es, 'top': top,
        'xml_lidos': lidos, 'xml_erros': erros_xml, 'linhas': linhas,
    }


# ------------------------------------------------------------------ HTML (painel animado; também é o que aparece no sistema)
_CSS = r"""
*{box-sizing:border-box}html,body{margin:0}body{font-family:"Segoe UI",system-ui,sans-serif;background:#eef1f7;color:#14203a;font-size:13px}
.wrap{padding:22px 26px 30px;max-width:1600px;margin:0 auto}
.hero{position:relative;overflow:hidden;border-radius:20px;padding:26px 30px;color:#fff;background:radial-gradient(900px 300px at 85% -40%,#3b82f6 0,transparent 60%),
 linear-gradient(120deg,#0b1736 0%,#13285a 55%,#1d3f8a 100%);display:grid;grid-template-columns:1fr auto;gap:24px;align-items:center;box-shadow:0 18px 40px -22px #0b1736}
.hero:after{content:"";position:absolute;right:-60px;bottom:-90px;width:320px;height:320px;border-radius:50%;border:40px solid rgba(255,255,255,.04)}
.hero .id{display:flex;gap:16px;align-items:center}.hero img{width:64px;height:64px;border-radius:16px;background:#fff;padding:4px}
.hero h1{margin:0;font-size:26px;letter-spacing:-.01em}.hero .emp{font-size:15px;font-weight:600;opacity:.95;margin-top:4px}
.hero .meta{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}.pill{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.18);border-radius:20px;padding:4px 11px;font-size:11.5px}
.gauge{position:relative;width:170px;height:170px}.gauge svg{transform:rotate(-90deg)}.gauge .c{position:absolute;inset:0;display:grid;place-items:center;text-align:center}
.gauge .c b{font-size:38px;font-weight:800;line-height:1}.gauge .c span{font-size:11px;opacity:.8;letter-spacing:.05em;text-transform:uppercase}
.gauge circle.v{transition:stroke-dashoffset 1.4s cubic-bezier(.2,.8,.2,1)}
.aviso{background:#fff7ed;border:1px solid #fed7aa;color:#7c2d12;border-radius:12px;padding:10px 14px;margin:14px 0 0;font-size:12.5px}
.kp{display:grid;grid-template-columns:repeat(5,1fr);gap:14px;margin:16px 0}
.k{background:#fff;border-radius:16px;padding:18px 18px 16px;box-shadow:0 1px 0 #e3e8f2,0 10px 24px -18px #1f2a44;position:relative;overflow:hidden;animation:sobe .6s ease both}
.k:before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c)}
.k .l{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#5a6785;font-weight:700;display:flex;align-items:center;gap:8px}
.k .l i{width:26px;height:26px;border-radius:8px;display:grid;place-items:center;background:color-mix(in srgb,var(--c) 14%,#fff);color:var(--c);font-style:normal;font-size:14px}
.k .v{font-size:30px;font-weight:800;margin-top:10px;letter-spacing:-.02em}.k .s{font-size:12px;color:#5a6785;margin-top:4px}
.k .bar2{display:flex;height:6px;border-radius:4px;overflow:hidden;background:#eef1f6;margin-top:10px}.k .bar2 i{display:block;height:6px;width:0;transition:width 1.2s ease}
.g2{display:grid;grid-template-columns:1.1fr 1.5fr 1.1fr;gap:14px;margin-bottom:14px}.g3{display:grid;grid-template-columns:1.4fr 1fr;gap:14px;margin-bottom:14px}
.card{background:#fff;border-radius:16px;padding:18px 20px;box-shadow:0 1px 0 #e3e8f2,0 10px 24px -18px #1f2a44;animation:sobe .6s ease both}
.card h3{margin:0 0 14px;font-size:14px;display:flex;justify-content:space-between;align-items:baseline}.card h3 small{font-weight:500;color:#5a6785;font-size:11.5px}
.es-row{margin:12px 0 4px}.es-row .t{display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:6px}.es-row .t b{font-size:13px}
.stk{display:flex;height:16px;border-radius:8px;overflow:hidden;background:#eef1f6}.stk i{display:block;height:16px;width:0;transition:width 1.2s ease;cursor:pointer}
.lg2{display:flex;gap:14px;font-size:11.5px;color:#5a6785;margin-top:12px}.lg2 b{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px}
.bar{display:grid;grid-template-columns:minmax(140px,240px) 1fr 44px 96px;align-items:center;gap:10px;margin:9px 0;font-size:12.5px;cursor:pointer}
.bar .t{background:#eef1f6;border-radius:6px;height:12px;overflow:hidden}.bar i{display:block;height:12px;border-radius:6px;background:linear-gradient(90deg,#ef4444,#b91c1c);width:0;transition:width 1.2s ease}
.bar b{text-align:right}.bar em{font-style:normal;color:#5a6785;text-align:right;font-size:11.5px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:10px}
.tile{border-radius:12px;padding:12px 12px 10px;color:#fff;cursor:pointer;min-height:78px;display:flex;flex-direction:column;justify-content:space-between;transition:transform .15s}
.tile:hover{transform:translateY(-2px)}.tile b{font-size:22px;font-weight:800}.tile span{font-size:11.5px;opacity:.95}
.top{width:100%;border-collapse:collapse;font-size:12px}.top td{padding:7px 4px;border-bottom:1px solid #eef1f6}.top td.n{text-align:right;white-space:nowrap}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 12px;align-items:center}.ch{border:1px solid #d5dbe8;border-radius:20px;padding:6px 12px;font-size:12px;background:#fff;cursor:pointer;transition:all .15s}
.ch:hover{border-color:#1e3a8a}.ch.on{background:#1e3a8a;color:#fff;border-color:#1e3a8a}
.busca{margin-left:auto;border:1px solid #d5dbe8;border-radius:20px;padding:7px 14px;width:280px;font:inherit}
table.it{width:100%;border-collapse:collapse;font-size:12px}table.it th{text-align:left;font-size:10.5px;text-transform:uppercase;color:#5a6785;padding:8px;border-bottom:1px solid #e3e8f2;position:sticky;top:0;background:#fff;z-index:1}
table.it td{padding:8px;border-bottom:1px solid #eef1f6;vertical-align:top}table.it td.n{text-align:right;white-space:nowrap}table.it tr:hover td{background:#f8faff}
.r{display:inline-block;padding:3px 9px;border-radius:10px;font-weight:700;font-size:11px;white-space:nowrap}.r.Dive{background:#fee2e2;color:#991b1b}.r.Corr{background:#dcfce7;color:#166534}
.lg{display:inline-block;padding:2px 8px;border-radius:6px;font-size:11px;font-weight:600;white-space:nowrap;color:#fff}.mut{color:#5a6785;font-size:11px}
.es{font-size:10.5px;font-weight:700;color:#5a6785}.pg{display:flex;gap:8px;align-items:center;justify-content:flex-end;margin-top:12px;font-size:12px}
.pg button{border:1px solid #d5dbe8;background:#fff;border-radius:8px;padding:6px 12px;cursor:pointer}
@keyframes sobe{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
@media (max-width:1200px){.kp{grid-template-columns:repeat(3,1fr)}.g2,.g3{grid-template-columns:1fr}}
@media print{body{background:#fff}.chips,.pg,.busca{display:none}.k,.card{animation:none;break-inside:avoid;box-shadow:0 0 0 1px #e3e8f2}table.it th{position:static}
 .hero{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

_JS = r"""
const D=JSON.parse(document.getElementById('dados').textContent);const L=D.linhas;const COR=D.cor;
const F={es:'',res:'',leg:'',tema:'',q:''};let pg=0;const POR=100;
const fm=v=>(v||0).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const pc=v=>(v||0).toLocaleString('pt-BR',{maximumFractionDigits:2})+'%';
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function anima(){document.querySelectorAll('[data-t]').forEach(el=>{const t=+el.dataset.t,m=el.dataset.m,ini=performance.now();
 const f=n=>{const p=Math.min(1,(n-ini)/1100),v=t*(1-Math.pow(1-p,3));el.textContent=m==='1'?'R$ '+fm(v):m==='p'?Math.round(v)+'%':Math.round(v).toLocaleString('pt-BR');if(p<1)requestAnimationFrame(f)};requestAnimationFrame(f)});
 setTimeout(()=>{document.querySelectorAll('[data-w]').forEach(i=>i.style.width=i.dataset.w);const g=document.querySelector('.gauge circle.v');if(g)g.style.strokeDashoffset=g.dataset.o},90)}
function vis(){const q=F.q.toLowerCase();return L.filter(l=>(!F.es||l.es===F.es)&&(!F.res||l.res===F.res)&&(!F.leg||l.legenda===F.leg)&&(!F.tema||l.tema===F.tema)&&
 (!q||(l.desc+' '+l.ncm+' '+l.nf+' '+l.cod+' '+l.cfop).toLowerCase().includes(q)))}
function tab(){const v=vis(),n=Math.max(1,Math.ceil(v.length/POR));if(pg>=n)pg=n-1;const p=v.slice(pg*POR,pg*POR+POR);
 document.getElementById('tb').innerHTML=p.map(l=>`<tr><td class="es">${l.es==='E'?'ENTRADA':'SAÍDA'}<div class="mut">${l.mod==='65'?'NFC-e':'NF-e'}</div></td><td>${esc(l.nf)}<div class="mut">${esc(l.data)}</div></td>
 <td>${esc(l.desc)}<div class="mut">${esc(l.cod)}${l.fonte==='XML'?' · item do XML':''}</div></td><td>${esc(l.ncm)}</td><td>${esc(l.cst)}</td><td>${esc(l.cfop)}</td>
 <td class="n">${l.aliq?pc(l.aliq):'—'}</td><td class="n">${l.icms?'R$ '+fm(l.icms):'—'}</td><td><span class="lg" style="background:${COR[l.legenda]||'#64748b'}">${esc(l.legenda)}</span></td>
 <td><span class="r ${l.res.slice(0,4)}">${l.res}</span></td><td>${esc(l.apont||'')}${l.cond?`<div class="mut">Condicional: ${esc(l.cond)}</div>`:''}<div class="mut">${esc(l.base)}</div></td></tr>`).join('')||'<tr><td colspan="11" class="mut">Nenhum item com esse filtro.</td></tr>';
 document.getElementById('pgi').textContent=`${v.length.toLocaleString('pt-BR')} item(ns) · página ${pg+1} de ${n}`}
function filtra(k,v){F[k]=F[k]===v?'':v;document.querySelectorAll('.ch[data-f]').forEach(c=>c.classList.toggle('on',F[c.dataset.f]===c.dataset.v&&c.dataset.v!==''));pg=0;tab();
 if(k!=='q')document.getElementById('itens').scrollIntoView({behavior:'smooth',block:'start'})}
document.querySelectorAll('[data-f]').forEach(c=>c.onclick=()=>filtra(c.dataset.f,c.dataset.v));
document.querySelectorAll('[data-es2]').forEach(c=>c.onclick=()=>{F.es='';F.res='';filtra('es',c.dataset.es2);if(c.dataset.r){F.res=c.dataset.r;tab()}});
document.getElementById('q').oninput=e=>{F.q=e.target.value;pg=0;tab()};
document.getElementById('ant').onclick=()=>{if(pg>0){pg--;tab()}};document.getElementById('prox').onclick=()=>{pg++;tab()};
anima();tab();
"""

COR_RES = {'Correto': '#16a34a', 'Divergente': '#dc2626'}
COR_LEG = {'S.T': '#2563eb', 'Tributado': '#475569', 'Redução de BC': '#0d9488', 'Isento': '#b45309', 'Diferido': '#7c3aed',
           'Suspenso': '#be185d', 'Monofásico': '#0f766e'}
ICONE = ''      # caminho do ícone do módulo (o Electron passa com --icone; dentro do pacote o renderer não fica acessível ao Python)


def _icone():
    p = ICONE or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'renderer', 'img', 'menu', 'm-fiscal-auditsped.png')
    try:
        import base64
        with open(p, 'rb') as fh:
            return 'data:image/png;base64,' + base64.b64encode(fh.read()).decode()
    except OSError:
        return ''


def _mil(n):
    return f'{n:,}'.replace(',', '.')


def gerar_html(res, pdf=False):
    e = _h.escape
    tot = max(res['itens'], 1)
    rc = res['resultado']
    pct = rc['Correto'] / tot * 100
    circ = 2 * 3.14159 * 70
    gauge = (f'<div class="gauge"><svg width="170" height="170" viewBox="0 0 170 170"><circle cx="85" cy="85" r="70" fill="none" stroke="rgba(255,255,255,.14)" '
             f'stroke-width="14"/><circle class="v" cx="85" cy="85" r="70" fill="none" stroke="#4ade80" stroke-width="14" stroke-linecap="round" '
             f'stroke-dasharray="{circ:.1f}" stroke-dashoffset="{circ if not pdf else circ * (1 - pct / 100):.1f}" data-o="{circ * (1 - pct / 100):.1f}"/></svg>'
             f'<div class="c"><div><b data-t="{pct:.0f}" data-m="p">{pct:.0f}%</b><br><span>conformidade</span></div></div></div>')
    pe, ps = res['por_es']['E'], res['por_es']['S']

    def es_row(rot, d, k):
        t = max(d['Correto'] + d['Divergente'], 1)
        return (f'<div class="es-row"><div class="t"><span>{rot}</span><b>{_mil(d["Correto"] + d["Divergente"])} itens</b></div><div class="stk">'
                f'<i data-es2="{k}" data-r="Correto" data-w="{d["Correto"] / t * 100:.2f}%" style="background:#16a34a"></i>'
                f'<i data-es2="{k}" data-r="Divergente" data-w="{d["Divergente"] / t * 100:.2f}%" style="background:#dc2626"></i></div>'
                f'<div class="lg2"><span><b style="background:#16a34a"></b>{_mil(d["Correto"])} corretos</span>'
                f'<span><b style="background:#dc2626"></b>{_mil(d["Divergente"])} divergentes</span></div></div>')
    mx = max([t[1] for t in res['tipos']] or [1])
    barras = ''.join(f'<div class="bar" data-f="tema" data-v="{e(t[0])}"><span>{e(t[0])}</span><span class="t"><i data-w="{t[1] / mx * 100:.1f}%"></i></span>'
                     f'<b>{_mil(t[1])}</b><em>{("R$ " + _fm(t[2])) if t[2] else "—"}</em></div>' for t in res['tipos'][:10]) \
        or '<div class="mut">Nenhuma divergência. 🎉</div>'
    tiles = ''.join(f'<div class="tile" data-f="leg" data-v="{e(k)}" style="background:linear-gradient(135deg,{COR_LEG.get(k, "#64748b")},'
                    f'{COR_LEG.get(k, "#64748b")}cc)"><b data-t="{q}">{_mil(q)}</b><span>{e(k)}{(" · " + LEG_ANEXO[k]) if k in LEG_ANEXO else ""}</span></div>'
                    for k, q in res['legendas'])
    top = ''.join(f'<tr><td>{e(t[0][:48])}<div class="mut">NCM {e(t[1])} · {"entradas e saídas" if len(t[4]) > 1 else ("entrada" if t[4] == "E" else "saída")}</div></td>'
                  f'<td class="n"><b>{t[2]}</b></td><td class="n">{("R$ " + _fm(t[3])) if t[3] else "—"}</td></tr>' for t in res['top']) \
        or '<tr><td class="mut">Nenhum produto com divergência.</td></tr>'
    avisos = []
    if res['sem_itens']:
        avisos.append(f'{_mil(len(res["sem_itens"]))} nota(s) de saída não têm os itens no SPED e os XMLs delas não foram selecionados: ficaram fora '
                      'da auditoria item a item. Selecione os XMLs das NF-e e NFC-e de saída do período.')
    if res['simples']:
        avisos.append(f"{res['simples']} item(ns) com CSOSN ficaram fora: esta auditoria é para empresas do Lucro Real e do Presumido.")
    dados = json.dumps({'linhas': res['linhas'] if not pdf else [], 'cor': COR_LEG}, ensure_ascii=False).replace('</', '<\\/')

    def k(c, ic, l, v, s, m='0', barra=''):
        return (f'<div class="k" style="--c:{c}"><div class="l"><i>{ic}</i>{l}</div><div class="v" data-t="{v}" data-m="{m}">'
                f'{("R$ " + _fm(v)) if m == "1" else _mil(v)}</div><div class="s">{s}</div>{barra}</div>')
    split = (f'<div class="bar2"><i data-w="{res["entradas"] / tot * 100:.2f}%" style="background:#6366f1"></i>'
             f'<i data-w="{res["saidas"] / tot * 100:.2f}%" style="background:#06b6d4"></i></div>')
    kpis = (k('#1e3a8a', '▤', 'Itens auditados', res['itens'], f"{_mil(res['entradas'])} entradas · {_mil(res['saidas'])} saídas", barra=split)
            + k('#16a34a', '✓', 'Corretos', rc['Correto'], f'{pct:.1f}% dos itens'.replace('.', ','))
            + k('#dc2626', '!', 'Divergentes', rc['Divergente'], f'{100 - pct:.1f}% dos itens'.replace('.', ','))
            + k('#7c3aed', 'R$', 'ICMS em risco', res['risco'], 'débito a menor + crédito indevido', '1')
            + k('#0891b2', '↺', 'ICMS pago a mais', res['pago_a_mais'], 'débito indevido (ex.: S.T com ICMS próprio)', '1'))
    if pdf:
        sel = [l for l in res['linhas'] if l['res'] == 'Divergente'][:5000]
        corpo = ''.join(f'<tr><td class="es">{"ENTRADA" if l["es"] == "E" else "SAÍDA"}</td><td>{e(l["nf"])}<div class="mut">{e(l["data"])}</div></td>'
                        f'<td>{e(l["desc"])}</td><td>{e(l["ncm"])}</td><td>{e(l["cst"])}</td><td>{e(l["cfop"])}</td>'
                        f'<td><span class="lg" style="background:{COR_LEG.get(l["legenda"], "#64748b")}">{e(l["legenda"])}</span></td>'
                        f'<td>{e(l["apont"])}<div class="mut">{e(l["base"])}</div></td></tr>' for l in sel)
        tabela = (f'<div class="card" id="itens"><h3>Itens divergentes <small>{_mil(len(sel))}</small></h3><table class="it"><thead><tr><th>E/S</th><th>NF</th>'
                  '<th>Produto</th><th>NCM</th><th>CST</th><th>CFOP</th><th>Legenda</th><th>Apontamento · base legal</th></tr></thead>'
                  f'<tbody>{corpo or "<tr><td colspan=8 class=mut>Nenhum item divergente.</td></tr>"}</tbody></table></div>')
    else:
        chips = ''.join(f'<span class="ch" data-f="es" data-v="{v}">{t}</span>' for v, t in (('E', 'Entradas'), ('S', 'Saídas')))
        chips += ''.join(f'<span class="ch" data-f="res" data-v="{r}">{r} {_mil(rc[r])}</span>' for r in ('Divergente', 'Correto'))
        chips += ''.join(f'<span class="ch" data-f="leg" data-v="{e(lg)}">{e(lg)}</span>' for lg, _q in res['legendas'])
        tabela = (f'<div class="card" id="itens"><h3>Itens auditados <small>clique nos gráficos para filtrar</small></h3><div class="chips">{chips}'
                  '<input class="busca" id="q" placeholder="buscar produto, NCM, código ou NF"></div>'
                  '<div style="overflow:auto;max-height:72vh"><table class="it"><thead><tr><th>E/S</th><th>NF</th><th>Produto</th><th>NCM</th><th>CST</th><th>CFOP</th>'
                  '<th>Alíq.</th><th>ICMS</th><th>Legenda</th><th>Resultado</th><th>Apontamento · condicional · base legal</th></tr></thead><tbody id="tb"></tbody></table></div>'
                  '<div class="pg"><span id="pgi"></span><button id="ant">‹ anterior</button><button id="prox">próxima ›</button></div></div>')
    fontes = f"S.T: Anexo VI até o {e(res['versao_st'])}"
    if res['versao_benef']:
        fontes += ' · ' + e(res['versao_benef'])
    ico = _icone()
    fixo = ('<script>document.querySelectorAll("[data-w]").forEach(i=>i.style.width=i.dataset.w)</script>' if pdf else '')
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Auditoria do SPED Fiscal · {e(res['empresa'])}</title><style>{_CSS}</style></head>
<body><div class="wrap">
<div class="hero"><div><div class="id">{f'<img src="{ico}" alt="">' if ico else ''}<div><h1>Auditoria do SPED Fiscal</h1>
<div class="emp">{e(res['empresa'])}</div></div></div><div class="meta"><span class="pill">CNPJ {e(res['cnpj'])}</span><span class="pill">IE {e(res['ie'])}</span>
<span class="pill">{e(res['periodo'])}</span><span class="pill">RICMS/RO · Dec. 22.721/2018</span></div>
<div class="meta"><span class="pill" style="opacity:.8">{fontes} · alíquotas: Lei 688/96, art. 27</span></div></div>{gauge}</div>
{''.join(f'<div class="aviso">{e(a)}</div>' for a in avisos)}
<div class="kp">{kpis}</div>
<div class="g2"><div class="card"><h3>Entradas × Saídas <small>resultado por lado</small></h3>{es_row('Entradas (NF-e)', pe, 'E')}{es_row('Saídas (NF-e e NFC-e)', ps, 'S')}</div>
<div class="card"><h3>Divergências por tipo <small>itens · ICMS em risco</small></h3>{barras}</div>
<div class="card"><h3>Produtos com mais divergências <small>itens · risco</small></h3><table class="top">{top}</table></div></div>
<div class="g3"><div class="card"><h3>Legenda pelo RICMS/RO <small>como cada produto é tributado em RO</small></h3><div class="tiles">{tiles}</div></div>
<div class="card"><h3>Como ler <small></small></h3><div class="mut" style="font-size:12.5px;line-height:1.6">
<b style="color:#166534">Correto</b>: a nota bate com a regra geral do produto ou com a exceção mostrada na CONDICIONAL.<br>
<b style="color:#991b1b">Divergente</b>: a nota não bate com nenhuma das duas — o apontamento diz o que seria o certo.<br>
<b>Legenda</b>: como o NCM é tributado em RO (S.T, isento, redução, diferido, suspenso, monofásico ou tributado).<br>
Só textos vigentes: revogados e redações anteriores ficam fora. Nada no SPED é alterado.</div></div></div>
{tabela}</div>
<script type="application/json" id="dados">{dados}</script>{'' if pdf else f'<script>{_JS}</script>'}{fixo}
</body></html>"""


# ------------------------------------------------------------------ Excel (modelo da planilha da equipe: aba "Relatorio")
def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    HDR = PatternFill('solid', fgColor='1F2937')
    HF = Font(name='Calibri', size=10, bold=True, color='FFFFFF')
    F = Font(name='Calibri', size=10)
    B = Font(name='Calibri', size=10, bold=True)
    BD = Border(bottom=Side(style='thin', color='E5E7EB'))
    RES = {'Divergente': ('FDE2E2', '991B1B'), 'Correto': ('E7F6EC', '166534')}
    # ---- Resumo
    ws = wb.active
    ws.title = 'Resumo'
    ws.sheet_view.showGridLines = False
    ws['A1'] = 'Auditoria do SPED Fiscal'
    ws['A1'].font = Font(name='Calibri', size=14, bold=True, color='1F2937')
    ws['A2'] = f"{res['empresa']} · CNPJ {res['cnpj']} · {res['periodo']}"
    ws['A3'] = (f"Regras: RICMS/RO (Dec. 22.721/2018) — S.T consolidada até o {res['versao_st']}"
                + (f" · benefícios {res['versao_benef']}" if res['versao_benef'] else ' · benefícios (Anexos I, II, III e V) ainda não carregados')
                + ' · alíquotas: Lei 688/96, art. 27 · gerado pelo FiscoCont+')
    for c in ('A2', 'A3'):
        ws[c].font = Font(name='Calibri', size=10, color='6B7280')

    def tab(r0, titulo, linhas, cols, fmts):
        ws.cell(r0, 1, titulo).font = Font(name='Calibri', size=11, bold=True, color='1F2937')
        for j, c in enumerate(cols, 1):
            x = ws.cell(r0 + 1, j, c)
            x.font, x.fill = HF, HDR
            x.alignment = Alignment(horizontal='left' if j == 1 else 'right')
        for i, l in enumerate(linhas):
            for j, v in enumerate(l, 1):
                x = ws.cell(r0 + 2 + i, j, v)
                x.font, x.border = F, BD
                if j > 1:
                    x.alignment = Alignment(horizontal='right')
                    x.number_format = fmts[j - 2]
        return r0 + 2 + len(linhas) + 1

    rc, tot = res['resultado'], max(res['itens'], 1)
    lin = [[k, rc[k], rc[k] / tot] for k in ('Correto', 'Divergente')] + [['Total', res['itens'], 1]]
    r = tab(5, 'Resultado', lin, ['Resultado', 'Itens', '%'], ['#,##0', '0.0%'])
    for i, k in enumerate(('Correto', 'Divergente')):
        bg, fg = RES[k]
        ws.cell(7 + i, 1).fill = PatternFill('solid', fgColor=bg)
        ws.cell(7 + i, 1).font = Font(name='Calibri', size=10, bold=True, color=fg)
    ws.cell(9, 1).font = B
    ws.cell(9, 2).font = B
    pe, ps = res['por_es']['E'], res['por_es']['S']
    r = tab(r, 'Entradas × Saídas', [['Entradas (NF-e)', pe['Correto'], pe['Divergente']], ['Saídas (NF-e e NFC-e)', ps['Correto'], ps['Divergente']]],
            ['', 'Corretos', 'Divergentes'], ['#,##0', '#,##0'])
    r = tab(r, 'Totais', [['Itens auditados', res['itens'], ''],
                          ['ICMS em risco (débito a menor + crédito indevido)', res['risco'], ''], ['ICMS pago a mais', res['pago_a_mais'], ''],
                          ['Notas de saída sem itens (sem C170 e sem XML)', len(res['sem_itens']), '']], ['', 'Valor', ''], ['#,##0.##', '@'])
    r = tab(r, 'Divergências por tipo', [[t[0], t[1], t[2]] for t in res['tipos']] or [['Nenhuma divergência', 0, 0]],
            ['Tipo', 'Itens', 'ICMS em risco (R$)'], ['#,##0', '#,##0.00'])
    r = tab(r, 'Por legenda (RICMS/RO)', [[f"{k}{(' (' + LEG_ANEXO[k] + ')') if k in LEG_ANEXO else ''}", q] for k, q in res['legendas']],
            ['Legenda', 'Itens'], ['#,##0'])
    r = tab(r, 'Produtos com mais divergências', [[f'{t[0]} (NCM {t[1]})', t[2], t[3]] for t in res['top']] or [['Nenhum', 0, 0]],
            ['Produto', 'Itens', 'ICMS em risco (R$)'], ['#,##0', '#,##0.00'])
    ws.column_dimensions['A'].width = 52
    ws.column_dimensions['B'].width = 14
    ws.column_dimensions['C'].width = 20
    # ---- Relatorio (as 8 colunas do modelo + RESULTADO, APONTAMENTO, BASE LEGAL)
    ws = wb.create_sheet('Relatorio')
    ws.sheet_view.showGridLines = False
    cols = ['NF', 'COD_ITEM', 'DESCRICAO', 'NCM', 'CST', 'CFOP', 'LEGENDA', 'CONDICIONAL', 'RESULTADO', 'APONTAMENTO', 'BASE LEGAL']
    wid = [10, 14, 44, 10, 6, 7, 15, 50, 12, 70, 40]
    for j, (c, w) in enumerate(zip(cols, wid), 1):
        x = ws.cell(1, j, c)
        x.font, x.fill = HF, HDR
        x.alignment = Alignment(vertical='center')
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.row_dimensions[1].height = 20
    fills = {k: (PatternFill('solid', fgColor=v[0]), Font(name='Calibri', size=10, bold=True, color=v[1])) for k, v in RES.items()}
    al_w = Alignment(vertical='top', wrap_text=True)
    al_t = Alignment(vertical='top')
    for i, l in enumerate(res['linhas'], 2):
        vals = [l['nf'], l['cod'], l['desc'], l['ncm'], l['cst'], l['cfop'], l['legenda'], l['cond'], l['res'], l['apont'], l['base']]
        for j, v in enumerate(vals, 1):
            x = ws.cell(i, j, v)
            x.font, x.border = F, BD
            x.alignment = al_w if j in (8, 10, 11) else al_t
        f, fo = fills[l['res']]
        x = ws.cell(i, 9)
        x.fill, x.font = f, fo
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f"A1:K{max(len(res['linhas']) + 1, 2)}"
    ws.page_setup.orientation = 'landscape'
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    # ---- notas sem itens (quando houver)
    if res['sem_itens']:
        ws = wb.create_sheet('Notas sem itens')
        ws.sheet_view.showGridLines = False
        for j, (c, w) in enumerate(zip(['E/S', 'Modelo', 'NF', 'Data', 'Chave', 'Valor'], [6, 8, 10, 12, 48, 14]), 1):
            x = ws.cell(1, j, c)
            x.font, x.fill = HF, HDR
            ws.column_dimensions[get_column_letter(j)].width = w
        for i, n in enumerate(res['sem_itens'], 2):
            for j, v in enumerate([n['es'], n['mod'], n['num'], n['data'], n['chave'], n['vl']], 1):
                x = ws.cell(i, j, v)
                x.font, x.border = F, BD
            ws.cell(i, 6).number_format = '#,##0.00'
        ws.freeze_panes = 'A2'
    wb.save(caminho)


# ------------------------------------------------------------------ CLI
def main_cli(argv):
    """auditoria-sped --sped arq.txt [--xmls pasta|zip ...] --json saida.json [--html arq.html] [--pdfhtml arq.html] [--xlsx arq.xlsx]"""
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None
    xmls = []
    if '--xmls' in argv:
        k = argv.index('--xmls') + 1
        while k < len(argv) and not argv[k].startswith('--'):
            xmls.append(argv[k])
            k += 1
    from fiscal_core import _read_text
    global ICONE
    ICONE = opt('--icone') or ''
    saida = opt('--json')
    try:
        texto = _read_text(opt('--sped'))
        if '|0000|' not in texto[:2000]:
            raise ValueError('O arquivo não é um SPED Fiscal (EFD ICMS/IPI).')
        res = analisar(texto, xmls)
        if opt('--html'):
            with open(opt('--html'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res))
        if opt('--pdfhtml'):
            with open(opt('--pdfhtml'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res, pdf=True))
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        resumo = {k: v for k, v in res.items() if k not in ('linhas', 'sem_itens')}
        resumo['sem_itens'] = len(res['sem_itens'])
        out = resumo
    except Exception as ex:  # pragma: no cover
        out = {'erro': str(ex)}
    if saida:
        with open(saida, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    else:
        print(json.dumps(out, ensure_ascii=False)[:2000])
    return 0


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
