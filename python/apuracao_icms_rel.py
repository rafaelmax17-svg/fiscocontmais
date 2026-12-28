# -*- coding: utf-8 -*-
"""Relatório da Apuração do ICMS a partir do arquivo do SPED Fiscal (EFD ICMS/IPI).

Mostra o mesmo conteúdo dos "Registros Fiscais da Apuração do ICMS" do PVA — E110 (operações próprias), demonstrativos
dos ajustes E111 por tipo (3º e 4º caracteres do código), ajustes de documentos fiscais (C197/D197) por nota e por código,
obrigações a recolher (E116) e, quando houver, ICMS-ST (E200/E210/E220/E250) e DIFAL/FCP (E300/E310/E316) — com a
identidade do FiscoCont+/Liddera. NÃO reproduz o relatório oficial: não leva recibo, assinatura nem hash do PVA (o modelo
do sistema vai para o cliente com o rodapé da Liddera; o modelo "pva", que imita o layout oficial, mantém o aviso e não é usado pela tela).
"""
import os
import re
import html as _h
from collections import defaultdict, OrderedDict


def _n(s):
    s = str(s or '').strip()
    try:
        return float(s.replace('.', '').replace(',', '.')) if ',' in s else float(s or 0)
    except ValueError:
        return 0.0


def _brl(v):
    s = f'{abs(v or 0):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return ('-' if (v or 0) < -0.004 else '') + s


def _dt(d):
    d = re.sub(r'\D', '', d or '')
    return f'{d[:2]}/{d[2:4]}/{d[4:8]}' if len(d) == 8 else (d or '')


def _e(s):
    return _h.escape(str(s if s is not None else ''))


def _cnpj(c):
    c = re.sub(r'\D', '', c or '')
    return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


E110_ROT = [
    ('VL_TOT_DEBITOS', 'Saídas e prestações com débito do imposto'),
    ('VL_AJ_DEBITOS', 'Valor total dos ajustes a débito (decorrentes do documento fiscal)'),
    ('VL_TOT_AJ_DEBITOS', 'Valor total dos ajustes a débito do imposto'),
    ('VL_ESTORNOS_CRED', 'Valor total dos estornos de créditos'),
    ('VL_TOT_CREDITOS', 'Valor total dos créditos por entradas e aquisições com crédito do imposto'),
    ('VL_AJ_CREDITOS', 'Valor total dos ajustes a crédito (decorrentes do documento fiscal)'),
    ('VL_TOT_AJ_CREDITOS', 'Valor total dos ajustes a crédito do imposto'),
    ('VL_ESTORNOS_DEB', 'Valor total dos estornos de débitos'),
    ('VL_SLD_CREDOR_ANT', 'Valor total do saldo credor do período anterior'),
    ('VL_SLD_APURADO', 'Valor do saldo devedor'),
    ('VL_TOT_DED', 'Valor total das deduções'),
    ('VL_ICMS_RECOLHER', 'Valor total do ICMS a recolher'),
    ('VL_SLD_CREDOR_TRANSPORTAR', 'Valor total do saldo credor a transportar para o período seguinte'),
    ('DEB_ESP', 'Valores recolhidos ou a recolher, extra-apuração'),
]
TIPO_3 = {'0': 'ICMS (operações próprias)', '1': 'ICMS-ST', '2': 'DIFAL', '3': 'FCP', '9': 'Outros'}
TIPO_4_E111 = {'0': 'Outros débitos', '1': 'Estorno de créditos', '2': 'Outros créditos', '3': 'Estorno de débitos', '4': 'Deduções do imposto apurado',
               '5': 'Débitos especiais', '9': 'Controle do ICMS extra-apuração'}
SECAO_E111 = {'0': ('Ajustes a débito', 'VL_TOT_AJ_DEBITOS'), '1': ('Estornos de créditos', 'VL_ESTORNOS_CRED'),
              '2': ('Ajustes a crédito', 'VL_TOT_AJ_CREDITOS'), '3': ('Estornos de débitos', 'VL_ESTORNOS_DEB'),
              '4': ('Deduções', 'VL_TOT_DED'), '5': ('Débitos especiais', 'DEB_ESP'), '9': ('Controle extra-apuração', None)}
# Tabela 5.3 (ajustes de documento fiscal, C197/D197): o 3º caractere é o TIPO do ajuste e o 4º o tipo de apuração —
# ao contrário da 5.1.1 (E111). 2.6.13: o relatório lia o 4º caractere e mostrava, ex., o RO40000002 (débito de diferencial
# de alíquota) como "crédito por entradas".
TIPO_4_C197 = {'0': 'Crédito por entradas', '1': 'Outros créditos', '2': 'Estorno de débitos', '3': 'Débito por saídas', '4': 'Outros débitos',
               '5': 'Estorno de créditos', '6': 'Informativo', '7': 'Outras obrigações', '8': 'Outras obrigações', '9': 'Informativo'}


def ler(path):
    try:
        linhas = open(path, encoding='utf-8').read().split('\n')
    except UnicodeDecodeError:
        linhas = open(path, encoding='latin-1').read().split('\n')
    r = {'cab': {}, 'e110': None, 'e111': [], 'e116': [], 'docs': [], 'st': [], 'difal': [], 'arquivo': os.path.basename(path)}
    doc = None
    atual_e111 = None
    st_uf = difal_uf = None
    for ln in linhas:
        ln = ln.rstrip('\r')
        if not ln.startswith('|'):
            continue
        c = ln.split('|')
        if len(c) < 3:
            continue
        reg = c[1]
        if reg == '0000' and len(c) > 10:
            r['cab'] = {'dt_ini': c[4], 'dt_fin': c[5], 'nome': c[6], 'cnpj': c[7] or c[8], 'uf': c[9], 'ie': c[10], 'fin': c[3]}
        elif reg in ('C100', 'D100'):
            if reg == 'C100' and len(c) > 10:
                doc = {'num': c[8], 'serie': c[7], 'mod': c[5], 'dt': c[10] or c[11], 'oper': c[2]}
            elif reg == 'D100' and len(c) > 10:
                doc = {'num': c[9], 'serie': c[7], 'mod': c[5], 'dt': c[11], 'oper': c[2]}
        elif reg in ('C197', 'D197') and doc and len(c) > 7:
            r['docs'].append({**doc, 'cod': c[2], 'desc': c[3], 'valor': _n(c[7]), 'bc': _n(c[5]), 'aliq': _n(c[6])})
        elif reg == 'E110' and len(c) > 15:
            r['e110'] = OrderedDict((k, _n(c[i + 2])) for i, (k, _) in enumerate(E110_ROT))
        elif reg == 'E111' and len(c) > 4:
            atual_e111 = {'cod': c[2], 'desc': c[3], 'valor': _n(c[4]), 'docs': []}
            r['e111'].append(atual_e111)
        elif reg == 'E112' and atual_e111 is not None and len(c) > 2:
            atual_e111['docs'].append(c[2])
        elif reg == 'E116' and len(c) > 10:
            r['e116'].append({'cod_or': c[2], 'valor': _n(c[3]), 'venc': c[4], 'receita': c[5], 'processo': c[6], 'mes_ref': c[10]})
        elif reg == 'E200' and len(c) > 4:
            st_uf = {'uf': c[2], 'dt_ini': c[3], 'dt_fin': c[4], 'e210': None, 'e250': []}
            r['st'].append(st_uf)
        elif reg == 'E210' and st_uf is not None and len(c) > 15:
            st_uf['e210'] = {'saldo_devedor': _n(c[12]) if len(c) > 12 else 0.0, 'recolher': _n(c[14]) if len(c) > 14 else 0.0,
                             'credor_transp': _n(c[15]) if len(c) > 15 else 0.0}
        elif reg == 'E250' and st_uf is not None and len(c) > 4:
            st_uf['e250'].append({'cod_or': c[2], 'valor': _n(c[3]), 'venc': c[4], 'receita': c[5] if len(c) > 5 else ''})
        elif reg == 'E300' and len(c) > 4:
            difal_uf = {'uf': c[2], 'e310': None}
            r['difal'].append(difal_uf)
        elif reg == 'E310' and difal_uf is not None and len(c) > 12:
            difal_uf['e310'] = {'difal_recolher': _n(c[12]) if len(c) > 12 else 0.0, 'fcp_recolher': _n(c[21]) if len(c) > 21 else 0.0}
    return r


def _descricoes(uf):
    try:
        import evolucao_tributaria as et
        tab, _ = et._descricoes(uf)
        return tab or {}
    except Exception:  # noqa: BLE001
        return {}


def gerar_html(r, logo='', exportar=False):
    cab, e110 = r['cab'], r['e110'] or OrderedDict((k, 0.0) for k, _ in E110_ROT)
    tab = _descricoes(cab.get('uf', ''))
    per = f'{_dt(cab.get("dt_ini"))} a {_dt(cab.get("dt_fin"))}'
    fin = 'Retificadora' if cab.get('fin') == '1' else 'Original'
    deb = e110['VL_TOT_DEBITOS'] + e110['VL_AJ_DEBITOS'] + e110['VL_TOT_AJ_DEBITOS'] + e110['VL_ESTORNOS_CRED']
    cred = e110['VL_TOT_CREDITOS'] + e110['VL_AJ_CREDITOS'] + e110['VL_TOT_AJ_CREDITOS'] + e110['VL_ESTORNOS_DEB'] + e110['VL_SLD_CREDOR_ANT']
    rec = e110['VL_ICMS_RECOLHER']
    transp = e110['VL_SLD_CREDOR_TRANSPORTAR']
    kpis = [('Débitos', deb, 'saídas + ajustes + estornos de créditos', '#e11d48'), ('Créditos', cred, 'entradas + ajustes + estornos + saldo anterior', '#16a34a'),
            ('ICMS a recolher', rec, 'operações próprias', '#2b3270'), ('Saldo credor a transportar', transp, 'para o período seguinte', '#7c3aed')]
    k_html = ''.join(f'<div class="k" style="--c:{c};animation-delay:{i * .08:.2f}s"><small>{a}</small><b data-v="{v:.2f}">R$ {_brl(v)}</b><em>{d}</em></div>'
                     for i, (a, v, d, c) in enumerate(kpis))
    destaque = {'VL_TOT_DEBITOS', 'VL_TOT_CREDITOS', 'VL_SLD_APURADO', 'VL_ICMS_RECOLHER', 'VL_SLD_CREDOR_TRANSPORTAR'}
    linhas = ''.join(f'<tr class="{"dz" if k in destaque else ""}"><td>{_e(rot)}</td><td class="r">{_brl(e110[k])}</td></tr>' for k, rot in E110_ROT)
    # demonstrativos E111 por 4º caractere
    grupos = defaultdict(list)
    for a in r['e111']:
        grupos[(a['cod'][2:3], a['cod'][3:4])].append(a)
    dem = ''
    for (t3, t4), itens in sorted(grupos.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        sec = SECAO_E111.get(t4, (TIPO_4_E111.get(t4, 'Ajustes'), None))[0]
        por_cod = defaultdict(float)
        trs = ''
        for a in itens:
            por_cod[a['cod']] += a['valor']
            nome_oficial = tab.get(a['cod'], '')
            trs += (f'<tr><td class="cd">{_e(a["cod"])}</td><td><b>{_e(nome_oficial) or "—"}</b><small>{_e(a["desc"])}'
                    f'{" · doc. " + _e(", ".join(a["docs"])) if a["docs"] else ""}</small></td><td class="r">{_brl(a["valor"])}</td></tr>')
        if len(por_cod) > 1 or len(itens) > 1:
            trs += ''.join(f'<tr class="sub"><td colspan="2">Total do código {_e(cd)}</td><td class="r">{_brl(v)}</td></tr>' for cd, v in por_cod.items())
        tot = sum(a['valor'] for a in itens)
        dem += (f'<section class="card an"><h3>Demonstrativo · {_e(sec)}<span class="tg">{_e(TIPO_3.get(t3, ""))} · {_e(TIPO_4_E111.get(t4, ""))}</span></h3>'
                f'<table><tr><th>Código</th><th>Descrição do ajuste</th><th class="r">Valor</th></tr>{trs}'
                f'<tr class="tt"><td colspan="2">Total</td><td class="r">{_brl(tot)}</td></tr></table></section>')
    # ajustes de documentos fiscais (C197/D197)
    docs_html = ''
    if r['docs']:
        g = defaultdict(list)
        for d in r['docs']:
            g[d['cod'][2:3]].append(d)                 # 3º caractere = tipo do ajuste (Tabela 5.3)
        for t4, itens in sorted(g.items()):
            itens.sort(key=lambda d: (d['cod'], re.sub(r'\D', '', d['dt'])[4:8] + re.sub(r'\D', '', d['dt'])[2:4] + re.sub(r'\D', '', d['dt'])[:2], d['num']))
            por_cod = defaultdict(float)
            trs = ''
            for d in itens:
                por_cod[d['cod']] += d['valor']
                trs += (f'<tr><td>{_e(d["num"])}</td><td>{_dt(d["dt"])}</td><td>{_e(d["serie"])}</td><td>{_e(d["mod"])}</td>'
                        f'<td>{"Entrada" if d["oper"] == "0" else "Saída"}</td><td class="cd">{_e(d["cod"])}</td>'
                        f'<td><b>{_e(tab.get(d["cod"], "") or (TAB53_RO.get(d["cod"], "") if cab.get("uf") == "RO" else ""))}</b><small>{_e(d["desc"])}</small></td><td class="r">{_brl(d["valor"])}</td></tr>')
            trs += ''.join(f'<tr class="sub"><td colspan="7">Total do código {_e(cd)} · {sum(1 for d in itens if d["cod"] == cd)} documento(s)</td><td class="r">{_brl(v)}</td></tr>'
                           for cd, v in sorted(por_cod.items()))
            tot = sum(d['valor'] for d in itens)
            nome = TIPO_4_C197.get(t4, 'Ajustes')
            docs_html += (f'<section class="card an"><h3>Ajustes provenientes de documentos fiscais · {_e(nome)}<span class="tg">C197/D197</span></h3>'
                          f'<table><tr><th>Nº doc.</th><th>Emissão</th><th>Série</th><th>Mod.</th><th>E/S</th><th>Código</th><th>Descrição</th><th class="r">Valor</th></tr>{trs}'
                          f'<tr class="tt"><td colspan="7">Total</td><td class="r">{_brl(tot)}</td></tr></table></section>')
    # obrigações a recolher
    ob = ''.join(f'<tr><td>{_e(o["cod_or"])} · {"ICMS a recolher" if o["cod_or"] == "000" else "ICMS extra-apuração" if o["cod_or"] == "090" else "obrigação"}</td>'
                 f'<td>{_e(o["receita"])}</td><td>{_dt(o["venc"])}</td><td>{_e(o["mes_ref"][:2] + "/" + o["mes_ref"][2:] if len(o["mes_ref"]) == 6 else o["mes_ref"])}</td>'
                 f'<td class="r">{_brl(o["valor"])}</td></tr>' for o in r['e116'])
    ob_html = (f'<section class="card an"><h3>Obrigações do ICMS a recolher<span class="tg">E116</span></h3><table><tr><th>Obrigação</th><th>Código da receita</th>'
               f'<th>Vencimento</th><th>Referência</th><th class="r">Valor</th></tr>{ob}</table></section>') if ob else ''
    st_html = ''
    for s in r['st']:
        e = s['e210'] or {}
        st_html += (f'<section class="card an"><h3>ICMS Substituição Tributária · UF {_e(s["uf"])}<span class="tg">E200/E210</span></h3><table>'
                    f'<tr><td>Saldo devedor</td><td class="r">{_brl(e.get("saldo_devedor", 0))}</td></tr><tr class="dz"><td>ICMS-ST a recolher</td><td class="r">{_brl(e.get("recolher", 0))}</td></tr>'
                    f'<tr><td>Saldo credor a transportar</td><td class="r">{_brl(e.get("credor_transp", 0))}</td></tr></table></section>')
    for s in r['difal']:
        e = s['e310'] or {}
        if e.get('difal_recolher') or e.get('fcp_recolher'):
            st_html += (f'<section class="card an"><h3>DIFAL / FCP · UF {_e(s["uf"])}<span class="tg">E300/E310</span></h3><table>'
                        f'<tr class="dz"><td>DIFAL a recolher</td><td class="r">{_brl(e.get("difal_recolher", 0))}</td></tr><tr><td>FCP a recolher</td><td class="r">{_brl(e.get("fcp_recolher", 0))}</td></tr></table></section>')
    logo_html = f'<img src="{logo}" alt="Liddera">' if logo else ''
    css = '''*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",system-ui,sans-serif;color:#1f2550;background:#f1f3f9}
@keyframes sobe{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}.an,.k{animation:sobe .6s cubic-bezier(.2,.7,.2,1) both}
@media print{*{animation:none!important}body{background:#fff}.wr{padding:10px 0}.k b{font-size:15px}.k{padding:10px 12px}.hd{padding:14px 18px}.card{box-shadow:none;border:1px solid #e3e6f0;break-inside:avoid}}
.hd{background:linear-gradient(110deg,#1d2252,#2b3270 70%,#3a3f86);color:#fff;padding:20px 34px;display:flex;gap:22px;align-items:center;position:relative}
.hd:after{content:"";position:absolute;left:0;right:0;bottom:0;height:4px;background:linear-gradient(90deg,#f26b2a,#ff9d5c)}
.hd img{height:34px}.hd .sep{width:1px;height:40px;background:#ffffff33}.hd h1{margin:0;font-size:19px}.hd p{margin:3px 0 0;font-size:12.5px;color:#c9cdf0}
.hd .fin{margin-left:auto;font-size:11px;font-weight:800;letter-spacing:.08em;background:#ffffff1f;padding:5px 10px;border-radius:8px}
.wr{max-width:1100px;margin:0 auto;padding:18px 22px 30px}
.kp{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:14px}.k{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 4px 14px #1d22520f;border-top:4px solid var(--c)}
.k small{display:block;font-size:11.5px;color:#6b7099;font-weight:700}.k b{display:block;font-size:20px;margin:4px 0 2px;color:var(--c);font-variant-numeric:tabular-nums}.k em{font-style:normal;font-size:11px;color:#8a8fb0}
.card{background:#fff;border-radius:14px;box-shadow:0 4px 14px #1d22520f;padding:16px 18px;margin-bottom:14px}
h3{margin:0 0 10px;font-size:15px;display:flex;align-items:center;gap:10px}.tg{font-size:10.5px;font-weight:700;color:#6b7099;background:#f1f3f9;padding:3px 8px;border-radius:6px}
table{width:100%;border-collapse:collapse;font-size:12.6px}th{text-align:left;font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;color:#7a83a6;padding:7px 8px;border-bottom:1px solid #eef0f6}
td{padding:7px 8px;border-bottom:1px solid #f3f4f9;vertical-align:top}td small{display:block;color:#8a93b4;font-size:11px;margin-top:1px}.r{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.cd{font-family:Consolas,monospace;font-size:12px;color:#3730a3;white-space:nowrap}.dz td{font-weight:700;background:#f8f9fd}.tt td{font-weight:800;border-top:2px solid #e3e6f0}.sub td{color:#4b5180;font-weight:600;background:#fbfbfe}
.ft{font-size:11px;color:#8a8fb0;text-align:center;margin-top:8px;line-height:1.5}'''
    js = '' if exportar else '''<script>document.querySelectorAll('[data-v]').forEach(function(el){var f=+el.dataset.v,t0=null,txt=el.textContent;
function p(t){if(!t0)t0=t;var k=Math.min(1,(t-t0)/900);k=1-Math.pow(1-k,3);el.textContent='R$ '+(f*k).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});if(k<1)requestAnimationFrame(p);else el.textContent=txt;}requestAnimationFrame(p);});</script>'''
    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Apuração do ICMS · {_e(cab.get("nome"))} · {per}</title><style>{css}</style></head><body>
<div class="hd">{logo_html}<span class="sep"></span><div><h1>Apuração do ICMS · Operações Próprias</h1><p>{_e(cab.get("nome"))} · CNPJ {_cnpj(cab.get("cnpj"))} · IE {_e(cab.get("ie"))} · {per}</p></div><span class="fin">{fin.upper()}</span></div>
<div class="wr"><div class="kp">{k_html}</div>
<section class="card an"><h3>Apuração do ICMS · período de {per}<span class="tg">E110</span></h3><table><tr><th>Descrição</th><th class="r">Valor (R$)</th></tr>{linhas}</table></section>
{dem}{docs_html}{ob_html}{st_html}
<div class="ft">Liddera | Inteligência em Negócios Ltda · www.lidderacont.com.br</div></div>{js}</body></html>'''


# ------------------------------------------------------------------ modelo do PVA (mesmo layout dos "Registros Fiscais da Apuração do ICMS")
E110_PVA = ['SAÍDAS E PRESTAÇÕES COM DÉBITO DO IMPOSTO', 'VALOR TOTAL DOS AJUSTES A DÉBITO (decorrentes do documento fiscal)',
            'VALOR TOTAL DOS AJUSTES A DÉBITO DO IMPOSTO', 'VALOR TOTAL DOS ESTORNOS DE CRÉDITOS',
            'VALOR TOTAL DOS CRÉDITOS POR ENTRADAS E AQUISIÇÕES COM CRÉDITO DO IMPOSTO', 'VALOR TOTAL DOS AJUSTES A CRÉDITO (decorrentes do documento fiscal)',
            'VALOR TOTAL DOS AJUSTES A CRÉDITO DO IMPOSTO', 'VALOR TOTAL DOS ESTORNOS DE DÉBITOS', 'VALOR TOTAL DO SALDO CREDOR DO período ANTERIOR',
            'VALOR DO SALDO DEVEDOR', 'VALOR TOTAL DAS DEDUÇÕES', 'VALOR TOTAL DO ICMS A RECOLHER',
            'VALOR TOTAL DO SALDO CREDOR A TRANSPORTAR PARA O período SEGUINTE', 'VALORES RECOLHIDOS OU A RECOLHER, EXTRA-APURAÇÃO']
E111_PVA = {'0': ('DOS AJUSTES A DÉBITO', '0 - Outros débitos'), '1': ('DOS ESTORNOS DE CRÉDITOS', '1 - Estorno de créditos'),
            '2': ('DOS AJUSTES A CRÉDITO', '2 - Outros créditos'), '3': ('DOS ESTORNOS DE DÉBITOS', '3 - Estorno de débitos'),
            '4': ('DAS DEDUÇÕES', '4 - Deduções do imposto apurado'), '5': ('DOS DÉBITOS ESPECIAIS', '5 - Débito especial'),
            '9': ('DO CONTROLE DO ICMS EXTRA-APURAÇÃO', '9 - Controle do ICMS extra-apuração')}
T3_PVA = {'0': '0 - ICMS (Operações próprias)', '1': '1 - ICMS - Substituição Tributária', '2': '2 - ICMS - Diferencial de Alíquota', '3': '3 - FCP',
          '9': '9 - Outros'}
# descrição oficial (tabela 5.3 da SEFIN-RO) dos códigos de ajuste de documento fiscal já conferidos; os demais usam o texto do C197
TAB53_RO = {'RO00000001': 'Crédito de ICMS pela aquisição de mercadoria de microempresa ou empresa de pequeno porte optante pelo Simples Nacional - Lei Complementar',
            'RO10000038': 'Crédito Presumido - Item 19 - Parte 2 - Anexo IV - Valor a crédito'}
APUR_C197 = {'0': '0 - ICMS (Operações próprias)', '1': '1 - ICMS - Substituição Tributária', '3': '3 - Sub-apuração', '4': '4 - Sub-apuração',
             '5': '5 - Sub-apuração'}
C197_GRUPOS = [('cred', ('0', '1', '2'), 'DEMONSTRATIVO DOS AJUSTES A CRÉDITO - provenientes de documentos fiscais', 'TOTAIS DE AJUSTES A CRÉDITO',
                ['0 - Crédito por entradas', '1 - Outros créditos', '2 - Estorno de débitos']),
               ('deb', ('3', '4', '5'), 'DEMONSTRATIVO DOS AJUSTES A DÉBITO - provenientes de documentos fiscais', 'TOTAIS DE AJUSTES A DÉBITO',
                ['3 - Débito por saídas', '4 - Outros débitos', '5 - Estorno de créditos']),
               ('inf', ('6', '7', '8', '9'), 'DEMONSTRATIVO DOS AJUSTES INFORMATIVOS - provenientes de documentos fiscais', 'TOTAIS DE AJUSTES INFORMATIVOS',
                ['6 - Dedução de imposto', '7 - Débitos especiais', '9 - Informativo'])]


def cabecalho_pva(r):
    cab = r['cab']
    return {'titulo': 'REGISTROS FISCAIS DA APURAÇÃO DO ICMS - OPERAÇÕES PRÓPRIAS', 'contribuinte': cab.get('nome', ''),
            'cnpj': _cnpj(cab.get('cnpj')), 'ie': cab.get('ie', ''), 'periodo': f'{_dt(cab.get("dt_ini"))} a {_dt(cab.get("dt_fin"))}'}


def gerar_html_pva(r, imprimir=False):
    cab, e110 = r['cab'], r['e110']
    tab = _descricoes(cab.get('uf', ''))
    h = cabecalho_pva(r)
    per = h['periodo']
    topo = (f'<div class="tit">{h["titulo"]}</div><table class="cab"><tr><td>CONTRIBUINTE: {_e(h["contribuinte"])}</td></tr>'
            f'<tr><td>CNPJ/CPF: {h["cnpj"]} &nbsp; INSCRIÇÃO ESTADUAL: {_e(h["ie"])}</td></tr><tr><td>PERÍODO DA ESCRITURAÇÃO: {per}</td></tr></table>')
    linhas = ''.join(f'<tr><td>{_e(t)}</td><td class="r">{_brl(e110[k])}</td></tr>' for (k, _), t in zip(E110_ROT, E110_PVA))
    corpo = (f'<table class="g"><tr class="h"><td>Descrição</td><td class="r">Valor R$</td></tr>'
             f'<tr><td colspan="2">Período de Apuração: {per}</td></tr>{linhas}</table>')

    def dem_e111(t4s):
        out = ''
        g = defaultdict(list)
        for a in r['e111']:
            if a['cod'][3:4] in t4s:
                g[(a['cod'][3:4], a['cod'][2:3])].append(a)
        for (t4, t3), itens in sorted(g.items()):
            nome, dec4 = E111_PVA.get(t4, ('DOS AJUSTES', t4))
            rows = ''.join(f'<tr><td>{_e(a["cod"])}</td><td>{_e((tab.get(a["cod"], "") + " " + a["desc"]).strip())}</td><td class="r">{_brl(a["valor"])}</td></tr>' for a in itens)
            cont, soma = defaultdict(int), defaultdict(float)
            for a in itens:
                cont[a['cod']] += 1
                soma[a['cod']] += a['valor']
            sub = ''.join(f'<tr class="b"><td colspan="2">VALOR TOTAL {nome} POR CÓDIGO: {_e(cd)}</td><td class="r">{_brl(v)}</td></tr>'
                          for cd, v in soma.items() if cont[cd] > 1)
            out += (f'<table class="g"><tr class="h"><td colspan="3">DEMONSTRATIVO DO VALOR TOTAL {nome}</td></tr>'
                    f'<tr class="dc"><td colspan="3"><table class="dec"><tr><td rowspan="2">Decodificação do código de ajuste</td><td>3º Caracter</td><td>4º Caracter</td></tr>'
                    f'<tr><td>{_e(T3_PVA.get(t3, t3))}</td><td>{_e(dec4)}</td></tr></table></td></tr>'
                    f'<tr class="h2"><td>Código do Ajuste</td><td>Descrição do Ajuste</td><td class="r">Valor do Ajuste</td></tr>{rows}{sub}'
                    f'<tr class="b"><td colspan="2">VALOR TOTAL {nome}</td><td class="r">{_brl(sum(a["valor"] for a in itens))}</td></tr></table>')
        return out

    def dem_c197():
        out = ''
        for _, t4s, tit, tot_rot, dec in C197_GRUPOS:
            itens = [d for d in r['docs'] if d['cod'][2:3] in t4s]     # 3º caractere = tipo do ajuste (Tabela 5.3)
            if not itens:
                continue
            t4 = itens[0]['cod'][3:4]                                   # 4º caractere = tipo de apuração
            ordem = {}
            for d in itens:
                ordem.setdefault(d['cod'], len(ordem))
            itens.sort(key=lambda d: ordem[d['cod']])
            rows = ''
            for d in itens:
                desc = TAB53_RO.get(d['cod']) if cab.get('uf') == 'RO' else None
                rows += (f'<tbody class="par"><tr class="d1"><td>{_e(d["num"])}</td><td>{_dt(d["dt"])}</td><td>{_e(d["serie"])}</td><td>{_e(d["cod"])}</td><td class="r">{_brl(d["valor"])}</td></tr>'
                         f'<tr class="d2"><td colspan="3">{_e(desc or d["desc"])}</td><td>{"Entrada" if d["oper"] == "0" else "Saída"}</td><td>{_e(d["mod"])}</td></tr></tbody>')
            cont, soma = defaultdict(int), defaultdict(float)
            for d in itens:
                cont[d['cod']] += 1
                soma[d['cod']] += d['valor']
            sub = ''.join(f'<tr class="b"><td colspan="4">{tot_rot} POR CÓDIGO: {_e(cd)}</td><td class="r">{_brl(v)}</td></tr>' for cd, v in soma.items() if cont[cd] > 1)
            out += (f'<table class="g"><tr class="h"><td colspan="5">{tit}</td></tr>'
                    f'<tr class="dc"><td colspan="5"><table class="dec"><tr><td rowspan="2">Decodificação do código de ajuste</td><td>3º Caracter</td><td>4º Caracter</td></tr>'
                    f'<tr><td>{"<br>".join(dec)}</td><td>{_e(APUR_C197.get(t4, t4))}</td></tr></table></td></tr>'
                    f'<tr class="h2"><td>Nº Documento</td><td>Data Emissão</td><td>Série</td><td>Código do Ajuste</td><td class="r">Valor do Ajuste</td></tr>'
                    f'<tr class="h2"><td colspan="3">Descrição do Ajuste</td><td>Entrada ou Saída</td><td>Modelo</td></tr>{rows}{sub}'
                    f'<tr class="b"><td colspan="4">{tot_rot}</td><td class="r">{_brl(sum(soma.values()))}</td></tr></table>')
        return out

    corpo += dem_e111(('0', '1')) + dem_c197() + dem_e111(('2', '3', '4', '5', '9'))
    rod = ('<div class="rod">Relatório elaborado pelo FiscoCont+ (Liddera) a partir do arquivo do SPED Fiscal '
           f'{_e(r["arquivo"])} · não é o relatório emitido pelo PVA/Sped e não contém dados de transmissão (recibo, assinatura ou hashcode).</div>')
    css = ('''body{margin:0;background:#8a8a8a;font-family:Arial,Helvetica,sans-serif}.pg{width:794px;margin:16px auto;background:#fff;padding:30px 36px;box-sizing:border-box;font-size:10px;color:#000}
.tit{font-weight:bold;font-size:11.5px;text-align:center;margin-bottom:6px}table{width:100%;border-collapse:collapse}.cab{margin-bottom:8px}.cab td{padding:1px 0;font-size:10px}
.g{margin-bottom:10px;page-break-inside:auto}.g td{border:1px solid #000;padding:2px 4px;vertical-align:top}.g tr{page-break-inside:avoid}.g .h td{font-weight:bold;background:#d9d9d9}
.g .h2 td{font-weight:bold}.par{page-break-inside:avoid;break-inside:avoid}.g .b td{font-weight:bold}.g .d1 td{border-bottom:0}.g .d2 td{border-top:0;font-size:9.5px}.dc>td{padding:0!important}
.dec td{border:0;border-right:1px solid #000;padding:2px 4px;font-size:9.5px}.dec td:last-child{border-right:0}.dec tr+tr td{border-top:1px solid #000}
.r{text-align:right;white-space:nowrap}.rod{margin-top:12px;border-top:1px solid #000;padding-top:5px;font-size:8.5px}
body.print{background:#fff}body.print .pg{width:auto;margin:0;padding:0}body.print .topo,body.print .rod{display:none}
@page{size:A4;margin:30mm 12mm 18mm 12mm}''')
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>{h["titulo"]} · {_e(h["contribuinte"])} · {per}</title><style>{css}</style></head>'
            f'<body class="{"print" if imprimir else ""}"><div class="pg"><div class="topo">{topo}</div>{corpo}{rod}</div></body></html>')


def main_cli(argv):
    import json
    def opt(nm):
        return argv[argv.index(nm) + 1] if nm in argv and argv.index(nm) + 1 < len(argv) else None
    out = {}
    try:
        r = ler(opt('--sped'))
        if not r['e110']:
            out = {'erro': 'O arquivo não tem o registro E110 (apuração do ICMS).'}
        else:
            logo = ''
            try:
                import __main__ as _m
                logo = _m._logo_uri(branca=True) if hasattr(_m, '_logo_uri') else ''   # cabeçalho escuro: logo sem fundo branco
            except Exception:  # noqa: BLE001
                pass
            if opt('--logo-arquivo') and os.path.exists(opt('--logo-arquivo')):
                import base64
                logo = 'data:image/png;base64,' + base64.b64encode(open(opt('--logo-arquivo'), 'rb').read()).decode()
            modelo = opt('--modelo') or 'sistema'
            with open(opt('--html'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html_pva(r, imprimir='--imprimir' in argv) if modelo == 'pva' else gerar_html(r, logo, exportar='--exportar' in argv))
            out = {'ok': True, 'empresa': r['cab'].get('nome'), 'cnpj': r['cab'].get('cnpj'), 'dt_ini': r['cab'].get('dt_ini'), 'fin': r['cab'].get('fin'),
                   'recolher': r['e110']['VL_ICMS_RECOLHER'], 'cab_pva': cabecalho_pva(r), 'arquivo': r['arquivo']}
    except Exception as e:  # noqa: BLE001
        out = {'erro': str(e)}
    if opt('--json'):
        with open(opt('--json'), 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    return 0
