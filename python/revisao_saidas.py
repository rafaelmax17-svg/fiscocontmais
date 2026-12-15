"""Revisão das notas de saída antes do fechamento (só Admin, por enquanto).

Lê os XMLs de NF-e/NFC-e emitidos pela empresa (pasta, arquivos ou .zip) e confere cada item com as MESMAS regras da
Auditoria do SPED Fiscal (auditoria_sped._auditar_saida + legenda pelo RICMS/RO): S.T, benefícios, alíquota interna e
interestadual, conta do ICMS. Acrescenta o DIFAL na venda para não contribuinte de outro estado (EC 87/2015; LC 190/2022)
e uma prévia da Reforma (grupo IBS/CBS no item). Não usa IA: as regras são do sistema.

Cada apontamento sai numa de quatro categorias:
  imposto  — muda o ICMS (destaque a mais ou a menos, DIFAL): nota complementar ou ajuste, decidido com o Admin;
  cce      — só o CFOP está errado e o imposto não muda: carta de correção (Ajuste SINIEF 01/07, cl. 14ª-A, § 1º-A);
  conferir — não muda o imposto, mas mexe em CST/benefício: conferir com o Admin;
  reforma  — prévia de 2027 (informativo).
Notas canceladas (evento 110111 na mesma pasta) ficam de fora.
"""
import json
import os
import re
import sys
import html as _h
from collections import Counter
from datetime import datetime
import xml.etree.ElementTree as ET

import auditoria_sped as AS

NS = AS.NS
_CAT_ROT = {'imposto': 'Muda o imposto', 'cce': 'Carta de correção', 'conferir': 'Conferir com o Admin', 'reforma': 'Reforma 2027 · prévia'}


def _so(s):
    return re.sub(r'\D', '', str(s or ''))


def _fm(v):
    return f'{float(v or 0):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _extra(txt):
    """O que a leitura da Auditoria não traz: finalidade, consumidor final, CRT, evento de cancelamento, DIFAL e IBS/CBS."""
    try:
        root = ET.fromstring(txt.encode('utf-8') if isinstance(txt, str) else txt)
    except ET.ParseError:
        return None
    ev = root.find(f'.//{NS}infEvento')
    if ev is not None and (AS._t(ev, f'{NS}tpEvento') == '110111'):
        return {'cancelamento': AS._t(ev, f'{NS}chNFe')}
    inf = root.find(f'.//{NS}infNFe')
    if inf is None:
        return None
    ide, emit = inf.find(f'{NS}ide'), inf.find(f'{NS}emit')
    itens = {}
    for det in inf.findall(f'{NS}det'):
        imp = det.find(f'{NS}imposto')
        uf = imp.find(f'{NS}ICMSUFDest') if imp is not None else None
        itens[det.get('nItem') or ''] = {
            'difal': AS._n(AS._t(uf, f'{NS}vICMSUFDest')) if uf is not None else 0.0,
            'tem_difal': uf is not None,
            'ibscbs': imp is not None and imp.find(f'{NS}IBSCBS') is not None,
        }
    return {'fin': AS._t(ide, f'{NS}finNFe'), 'ind_final': AS._t(ide, f'{NS}indFinal'), 'crt': AS._t(emit, f'{NS}CRT'),
            'emit_nome': AS._t(emit, f'{NS}xNome'),
            'itens': itens}


def ler(caminhos):
    from fiscal_core import coletar_xmls, _read_text
    docs, canceladas, erros = {}, set(), 0
    for c in coletar_xmls(caminhos or []):
        try:
            txt = _read_text(c)
            ex = _extra(txt)
            if ex and ex.get('cancelamento'):
                canceladas.add(ex['cancelamento'])
                continue
            d = AS.ler_xml(txt)
        except Exception:  # noqa: BLE001 — arquivo que não é XML de nota
            d, ex = None, None
        if not d or not d.get('chave'):
            erros += 1 if (d is None and ex is None) else 0
            continue
        d['extra'] = ex or {}
        docs[d['chave']] = d
    return docs, canceladas, erros


def _como_esta(it):
    s = f"CFOP {it['cfop']} · CST {it['cst'] or '—'}"
    if it['icms'] > 0:
        s += f" · ICMS R$ {_fm(it['icms'])} ({_fm(it['aliq'])}%)"
    else:
        s += ' · sem ICMS'
    return s


def revisar(caminhos):
    docs, canceladas, erros = ler(caminhos)
    # a empresa: o emitente que mais aparece nas notas de saída
    saidas = [d for d in docs.values() if d.get('tp') == '1']
    cont = Counter(_so(d['emit']) for d in saidas)
    if not cont:
        raise ValueError('Nenhuma nota de saída (NF-e/NFC-e emitida) nos arquivos escolhidos.')
    emit = cont.most_common(1)[0][0]
    outras = sum(n for e, n in cont.items() if e != emit)
    notas = [d for d in saidas if _so(d['emit']) == emit and d['chave'] not in canceladas]
    n_canc = sum(1 for d in saidas if _so(d['emit']) == emit and d['chave'] in canceladas)
    notas.sort(key=lambda d: (d['data'], d['mod'], int(d['num'] or 0)))

    linhas, sem_apont, itens_tot, simples = [], 0, 0, 0
    datas = []
    for d in notas:
        datas.append(d['data'])
        ex = d.get('extra') or {}
        y, m = (d['data'] or '0000-00')[:4], (d['data'] or '0000-00')[5:7]
        dt_ini = f'01{m}{y}'
        data8 = (d['data'] or '').replace('-', '')
        teve = False
        sem_ibs = 0
        for it in d['itens']:
            itens_tot += 1
            ncm = _so(it.get('ncm'))
            if it.get('csosn'):
                simples += 1
                continue
            leg, _cond, _base, info = AS.legenda(ncm, data8, dt_ini, it.get('cest') or '')
            ach = [a for a in AS._auditar_saida(dict(it, ncm=ncm), d, dt_ini, leg, info) if a[0] == 'Divergente']
            xi = (ex.get('itens') or {}).get(it.get('item') or '', {})
            cf = it.get('cfop') or ''
            # DIFAL: venda para consumidor final NÃO contribuinte de outro estado (EC 87/2015; LC 190/2022)
            if cf[:1] == '6' and cf[1:] in AS.VENDA_FIM and d.get('ind_ie') == '9' and ex.get('ind_final') == '1' \
                    and not (xi.get('difal') or 0) > 0:
                cf_ok = {'101': '6107', '102': '6108'}.get(cf[1:], '')
                txt = ('Venda para consumidor final não contribuinte de outro estado' + (f" ({d.get('dest_uf')})" if d.get('dest_uf') else '')
                       + ' sem o DIFAL no item: nessa operação a diferença entre a alíquota interna do estado de destino e a '
                       'interestadual é recolhida para o destino.' + (f' O CFOP dessa venda é {cf_ok}.' if cf_ok else ''))
                ach.append(('Divergente', 'DIFAL não contribuinte', txt, 'CF/88, art. 155, § 2º, VII e VIII (EC 87/2015); LC 87/96 com a LC 190/2022', None))
            if ex.get('crt') == '3' and d['data'] >= '2026-01-01' and not xi.get('ibscbs'):
                sem_ibs += 1
            for _s, tema, txt, base, imp in ach:
                so_cfop = tema == 'CFOP da S.T'
                if tema == 'DIFAL não contribuinte':
                    cat = 'imposto'
                elif imp:
                    cat = 'imposto'
                elif so_cfop:
                    cat = 'cce'
                else:
                    cat = 'conferir'
                prob = AS.PROBLEMAS.get(tema)
                deveria = prob[1] if prob else ('CFOP 6108 (ou 6107) e DIFAL do estado de destino' if tema == 'DIFAL não contribuinte' else '')
                if cat == 'imposto':
                    if tema == 'DIFAL não contribuinte':
                        como = 'Recolher o DIFAL para o estado de destino (GNRE) e corrigir a emissão; decidir com o Admin.'
                    elif imp and imp < 0:
                        como = 'ICMS destacado a mais: CC-e não serve. Estorno/ajuste do débito na apuração; decidir com o Admin.'
                    else:
                        como = 'ICMS a menor: nota complementar de ICMS ou ajuste na apuração; decidir com o Admin.'
                elif cat == 'cce':
                    como = 'Pode corrigir por carta de correção (CC-e): só o CFOP muda; base, alíquota e valor ficam iguais.'
                else:
                    como = (prob[2] + '. ' if prob else '') + 'Não muda o imposto: conferir com o Admin antes de corrigir.'
                linhas.append({'cat': cat, 'tema': tema, 'titulo': prob[0] if prob else 'DIFAL não recolhido',
                               'mod': 'NFC-e' if d['mod'] == '65' else 'NF-e', 'num': d['num'], 'serie': d['ser'],
                               'data': '/'.join(reversed((d['data'] or '').split('-'))), 'chave': d['chave'],
                               'dest': d.get('dest_nome') or '', 'uf': d.get('dest_uf') or '',
                               'item': it.get('item') or '', 'desc': it.get('desc') or '', 'ncm': ncm, 'cfop': cf,
                               'cst': it.get('cst') or '', 'esta': _como_esta(it), 'deveria': deveria, 'porque': txt,
                               'base': base, 'como': como, 'impacto': round(imp, 2) if imp else 0.0})
                teve = True
        if sem_ibs:
            linhas.append({'cat': 'reforma', 'tema': 'IBS/CBS', 'titulo': 'Itens sem o grupo IBS/CBS',
                           'mod': 'NFC-e' if d['mod'] == '65' else 'NF-e', 'num': d['num'], 'serie': d['ser'],
                           'data': '/'.join(reversed((d['data'] or '').split('-'))), 'chave': d['chave'],
                           'dest': d.get('dest_nome') or '', 'uf': d.get('dest_uf') or '', 'item': '', 'desc': f'{sem_ibs} item(ns)',
                           'ncm': '', 'cfop': '', 'cst': '', 'esta': 'Sem o grupo IBS/CBS (cClassTrib) no item',
                           'deveria': 'Grupo IBS/CBS com CST e cClassTrib', 'base': 'LC 214/2025; NT 2025.002 (NF-e)',
                           'porque': 'Em 2026 o IBS e a CBS saem na nota em caráter de teste; a partir de 2027 a CBS passa a ser cobrada. '
                                     'Vale conferir se o emissor do cliente já preenche o grupo.',
                           'como': 'Informativo: ajustar o cadastro do emissor do cliente antes de 2027.', 'impacto': 0.0})
        if not teve:
            sem_apont += 1

    por = Counter(l['cat'] for l in linhas)
    notas_cat = {c: len({l['chave'] for l in linhas if l['cat'] == c}) for c in _CAT_ROT}
    impacto = round(sum(abs(l['impacto']) for l in linhas if l['cat'] == 'imposto'), 2)
    nome = next(((d.get('extra') or {}).get('emit_nome') for d in notas if (d.get('extra') or {}).get('emit_nome')), '')
    periodo = ''
    if datas:
        a, b = min(datas), max(datas)
        periodo = f"{'/'.join(reversed(a.split('-')))} a {'/'.join(reversed(b.split('-')))}"
    return {'cnpj': emit, 'nome': nome, 'periodo': periodo, 'notas': len(notas), 'itens': itens_tot, 'canceladas': n_canc,
            'outras_empresas': outras, 'erros': erros, 'simples': simples, 'sem_apontamento': sem_apont,
            'por_cat': dict(por), 'notas_cat': notas_cat, 'impacto': impacto, 'linhas': linhas,
            'gerado': datetime.now().strftime('%d/%m/%Y %H:%M')}


def gerar_html(res, logo=''):
    dados = json.dumps(res, ensure_ascii=False).replace('</', '<\\/')
    lg = f'<img src="{logo}" alt="" class="lg">' if logo else ''
    return _HTML.replace('%%LOGO%%', lg).replace('%%DADOS%%', dados)


def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = 'Apontamentos'
    cab = ['Categoria', 'Modelo', 'Número', 'Série', 'Data', 'Destinatário', 'UF', 'Item', 'Produto', 'NCM', 'CFOP', 'CST',
           'O que está na nota', 'O que deveria ser', 'Por quê', 'Como corrigir', 'Base legal', 'Impacto no ICMS (R$)', 'Chave']
    ws.append(cab)
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1B2350')
    ordem = {'imposto': 0, 'cce': 1, 'conferir': 2, 'reforma': 3}
    for l in sorted(res['linhas'], key=lambda x: (ordem[x['cat']], x['data'][-4:] + x['data'][3:5] + x['data'][:2], x['num'])):
        ws.append([_CAT_ROT[l['cat']], l['mod'], l['num'], l['serie'], l['data'], l['dest'], l['uf'], l['item'], l['desc'], l['ncm'],
                   l['cfop'], l['cst'], l['esta'], l['deveria'], l['porque'], l['como'], l['base'], l['impacto'] or None, l['chave']])
    larg = [16, 8, 10, 6, 11, 30, 5, 6, 34, 11, 7, 6, 34, 34, 60, 50, 40, 14, 46]
    for i, w in enumerate(larg):
        ws.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=c.column in (13, 14, 15, 16, 17))
        row[17].number_format = '#,##0.00'
    ws.freeze_panes = 'A2'
    wb.save(caminho)


_HTML = r'''<!DOCTYPE html><html lang="pt-br"><head><meta charset="utf-8"><title>Revisão das notas de saída</title><style>
*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",system-ui,sans-serif;background:#f3f5fb;color:#1c2340}
.top{background:linear-gradient(120deg,#1b2350,#2c3a78);color:#fff;padding:20px 28px 66px;display:flex;gap:16px;align-items:center}
.top .lg{height:44px;background:#fff;border-radius:10px;padding:4px 7px}.top small{letter-spacing:.14em;font-weight:700;color:#ffb48f;font-size:11.5px}
.top h1{margin:4px 0 3px;font-size:22px}.top p{margin:0;color:#c8cdea;font-size:13px}
.wrap{padding:0 28px 28px;margin-top:-48px}.card{background:#fff;border-radius:14px;padding:16px 18px;box-shadow:0 4px 14px #1b235014;margin-bottom:14px;animation:sobe .5s both}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:14px}.k{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 4px 14px #1b235014;border-top:4px solid var(--c);animation:sobe .45s both;cursor:pointer}
.k span{font-size:12px;color:#6b7394;font-weight:600}.k b{display:block;font-size:25px;margin:4px 0 2px;font-variant-numeric:tabular-nums}.k i{font-style:normal;font-size:12px;color:#6b7394}
h3{margin:0 0 4px;font-size:15.5px}.sub{font-size:12.5px;color:#6b7394;margin-bottom:12px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:0 0 12px}.chip{font:600 12px "Segoe UI",sans-serif;padding:6px 12px;border-radius:99px;background:#eef1fa;color:#46507a;border:0;cursor:pointer}
.chip.on{background:#1b2350;color:#fff}.q{margin-left:auto;border:1px solid #d8dcea;border-radius:9px;padding:7px 10px;width:260px;font-size:12.5px;outline:0}
table{width:100%;border-collapse:collapse;font-size:12.6px}th{text-align:left;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:#6b7394;padding:9px 10px;border-bottom:1px solid #e6e9f3;background:#fafbff;position:sticky;top:0}
td{padding:10px;border-bottom:1px solid #f0f2f8;vertical-align:top}.mono{font-family:Consolas,monospace;font-weight:700}.mut{color:#6b7394;font-size:11.5px}
.pill{display:inline-block;font-size:11px;font-weight:700;border-radius:99px;padding:3px 9px;white-space:nowrap;margin-bottom:4px}
.c-imposto{background:#fde2e2;color:#b42318}.c-cce{background:#e6ecff;color:#2f4090}.c-conferir{background:#fff1d6;color:#9a5b00}.c-reforma{background:#eef1fa;color:#46507a}
.why{color:#46507a;line-height:1.45;max-width:440px}.imp{display:block;margin-top:5px;font-size:12px;font-weight:700;color:#b42318}.imp.mais{color:#9a5b00}
.lei{display:block;margin-top:5px;font-size:11px;color:#6b7394}.como{font-size:12px;color:#46507a;max-width:300px}
.vazio{padding:30px;text-align:center;color:#6b7394}.info{font-size:12px;color:#6b7394;margin:-4px 0 12px}
@keyframes sobe{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.card,.k{animation:none}}
</style></head><body>
<div class="top">%%LOGO%%<div><small>FISCAL · ANTES DO FECHAMENTO</small><h1>Revisão das notas de saída</h1><p id="sub"></p></div></div>
<div class="wrap"><div class="kpis" id="kpis"></div><div class="info" id="info"></div>
<div class="card"><h3>Apontamentos, nota a nota</h3><div class="sub">Regras do RICMS/RO (as mesmas da Auditoria do SPED) e o DIFAL da venda para não contribuinte de outro estado. Cada apontamento diz como corrigir.</div>
<div class="bar" id="bar"></div><div style="max-height:calc(100vh - 330px);overflow:auto"><table><thead><tr><th>Nota · item</th><th>O que está na nota</th><th>O que deveria ser</th><th>Por quê</th><th>Como corrigir</th></tr></thead><tbody id="tb"></tbody></table></div></div></div>
<script>
const D=%%DADOS%%;const $=s=>document.querySelector(s);
const e=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const n=v=>(+v||0).toLocaleString('pt-BR');const brl=v=>(+v||0).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const ROT={imposto:'Muda o imposto',cce:'Carta de correção',conferir:'Conferir com o Admin',reforma:'Reforma 2027 · prévia'};
const cnpj=c=>c.length===14?c.replace(/(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})/,'$1.$2.$3/$4-$5'):c;
$('#sub').textContent=`${D.nome?D.nome+' · ':''}CNPJ ${cnpj(D.cnpj)} · ${D.periodo} · ${n(D.notas)} notas · ${n(D.itens)} itens`;
const K=[['','Notas revisadas',D.notas,`${n(D.itens)} itens`,'#1b2350'],
 ['imposto','Mudam o imposto',D.notas_cat.imposto||0,D.impacto?`R$ ${brl(D.impacto)} de ICMS em jogo`:'—','#d93025'],
 ['cce','Carta de correção',D.notas_cat.cce||0,'só o CFOP; o imposto não muda','#2f4090'],
 ['conferir','Conferir com o Admin',D.notas_cat.conferir||0,'CST ou benefício; não muda o imposto','#f29900'],
 ['ok','Sem apontamento',D.sem_apontamento,D.notas?`${(100*D.sem_apontamento/D.notas).toLocaleString('pt-BR',{maximumFractionDigits:1})}% das notas`:'','#0f9d58']];
$('#kpis').innerHTML=K.map(([k,t,v,s,c],i)=>`<div class="k" data-f="${k}" style="--c:${c};animation-delay:${i*.06}s"><span>${t}</span><b data-v="${v}">0</b><i>${e(s)}</i></div>`).join('');
const inf=[];if(D.canceladas)inf.push(`${n(D.canceladas)} nota(s) cancelada(s) ficaram de fora`);if(D.simples)inf.push(`${n(D.simples)} item(ns) do Simples Nacional (CSOSN) não entram nas regras do ICMS normal`);
if(D.outras_empresas)inf.push(`${n(D.outras_empresas)} nota(s) de outro emitente ficaram de fora`);if(D.erros)inf.push(`${n(D.erros)} arquivo(s) não lidos`);$('#info').textContent=inf.join(' · ');
const t0=performance.now();const bs=[...document.querySelectorAll('.k b')];
(function sobe(now){const k=Math.min(1,(now-t0)/900),q=1-Math.pow(1-k,3);bs.forEach(b=>b.textContent=n(Math.round(+b.dataset.v*q)));if(k<1)requestAnimationFrame(sobe);})(t0);
let filtro='',busca='';const cats=['imposto','cce','conferir','reforma'].filter(c=>D.por_cat[c]);
$('#bar').innerHTML=`<button class="chip on" data-f="">Todas (${n(D.linhas.length)})</button>`+cats.map(c=>`<button class="chip" data-f="${c}">${ROT[c]} (${n(D.por_cat[c])})</button>`).join('')+'<input class="q" id="q" placeholder="Buscar nota, produto, NCM ou CFOP">';
function desenha(){const L=D.linhas.filter(l=>(!filtro||l.cat===filtro)&&(!busca||`${l.num} ${l.desc} ${l.ncm} ${l.cfop} ${l.dest}`.toLowerCase().includes(busca)));
 $('#tb').innerHTML=L.slice(0,2000).map(l=>`<tr><td><b>${l.mod} ${e(l.num)}</b>${l.item?` · item ${e(l.item)}`:''}<div class="mut">${e(l.desc)}${l.ncm?` · NCM ${e(l.ncm)}`:''}</div><div class="mut">${e(l.data)}${l.dest?' · '+e(l.dest):''}${l.uf?' ('+e(l.uf)+')':''}</div></td>
 <td>${e(l.esta)}</td><td>${e(l.deveria)}</td><td class="why"><b>${e(l.titulo)}.</b> ${e(l.porque)}${l.impacto?`<span class="imp ${l.impacto>0?'':'mais'}">${l.impacto>0?'ICMS a menor':'ICMS destacado a mais'}: R$ ${brl(Math.abs(l.impacto))}</span>`:''}<span class="lei">${e(l.base)}</span></td>
 <td><span class="pill c-${l.cat}">${ROT[l.cat]}</span><div class="como">${e(l.como)}</div></td></tr>`).join('')
 +(L.length>2000?`<tr><td colspan="5" class="vazio">Mostrando 2.000 de ${n(L.length)} — a lista completa está no Excel.</td></tr>`:'')
 +(L.length?'':`<tr><td colspan="5" class="vazio">${D.linhas.length?'Nada com esse filtro.':'Nenhum apontamento: as notas estão de acordo com as regras.'}</td></tr>`);
 document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('on',x.dataset.f===filtro));}
document.querySelectorAll('.chip').forEach(x=>x.onclick=()=>{filtro=x.dataset.f;desenha();});
document.querySelectorAll('.k').forEach(x=>x.onclick=()=>{const f=x.dataset.f;if(f==='ok'||!cats.includes(f)&&f)return;filtro=f;desenha();});
$('#q').oninput=ev=>{busca=ev.target.value.trim().toLowerCase();desenha();};desenha();
</script></body></html>'''


def main_cli(argv):
    def opt(nm):
        return argv[argv.index(nm) + 1] if nm in argv and argv.index(nm) + 1 < len(argv) else None
    js = opt('--json')
    try:
        if opt('--resultado'):
            with open(opt('--resultado'), encoding='utf-8') as fh:
                res = json.load(fh)
        else:
            with open(opt('--lista'), encoding='utf-8') as fh:
                caminhos = json.load(fh)
            res = revisar(caminhos)
        if opt('--html'):
            logo = ''
            try:
                import __main__ as _m
                logo = _m._logo_uri() if hasattr(_m, '_logo_uri') else ''
            except Exception:  # noqa: BLE001
                pass
            with open(opt('--html'), 'w', encoding='utf-8') as fh:
                fh.write(gerar_html(res, logo))
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        out = res
    except Exception as e:  # noqa: BLE001
        out = {'erro': str(e)}
    if js:
        with open(js, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    return 0 if 'erro' not in out else 1


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
