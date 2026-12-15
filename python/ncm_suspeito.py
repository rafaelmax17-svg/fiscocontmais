"""NCM suspeito no cadastro de produtos (só Admin, por enquanto).

Fases (o Electron chama em sequência):
  preparar — lê o 0200 do SPED Fiscal e monta a lista de produtos (código, descrição, NCM, descrição oficial do NCM,
             se o NCM existe na tabela). O que vai para a análise é só descrição + NCM: nada de nome, CNPJ ou IE.
  concluir — recebe os suspeitos devolvidos pela análise (função ncmSuspeito na nuvem), confere cada NCM sugerido na
             tabela oficial (o que não existe é descartado) e calcula se a troca muda a tributação: ICMS pelo RICMS/RO
             (mesma legenda da Auditoria do SPED) e PIS/COFINS pelas tabelas da EFD-Contribuições.
  xlsx     — planilha com os suspeitos e a decisão de cada um (Confirmar / Manter) marcada na tela.
NCM vazio, com menos de 8 dígitos ou que não existe na tabela entra sempre, mesmo sem a análise.
"""
import json
import re
import sys
from datetime import date, datetime

import auditoria_sped as AS
import consulta_ncm as CN


def _so(s):
    return re.sub(r'\D', '', str(s or ''))


def fmt(n):
    n = _so(n)
    return f'{n[:4]}.{n[4:6]}.{n[6:8]}' if len(n) == 8 else n


def ler_0200(texto):
    emp, prods, usos = {}, {}, {}
    for ln in texto.splitlines():
        c = ln.split('|')
        if len(c) < 3:
            continue
        r = c[1]
        if r == '0000':
            emp = {'nome': c[6] if len(c) > 6 else '', 'cnpj': c[7] if len(c) > 7 else '', 'dt_ini': c[4], 'dt_fin': c[5]}
        elif r == '0200' and len(c) > 8:
            prods[c[2]] = {'cod': c[2], 'desc': c[3].strip(), 'tipo': c[7] if len(c) > 7 else '', 'ncm': _so(c[8]),
                           'cest': _so(c[13]) if len(c) > 13 else ''}
        elif r == 'C170' and len(c) > 3:
            usos[c[3]] = usos.get(c[3], 0) + 1
    return emp, prods, usos


def preparar(texto, tabela=None):
    emp, prods, usos = ler_0200(texto)
    tab, fonte = CN._tabela(tabela)
    itens = []
    for i, p in enumerate(prods.values()):
        n = p['ncm']
        itens.append(dict(p, i=i, usos=usos.get(p['cod'], 0), ncm_desc=CN._limpa(tab.get(n, '')) if tab else '',
                          existe=(n in tab) if (tab and len(n) == 8) else (len(n) == 8)))
    return {'emp': emp, 'itens': itens, 'tabela': fonte}


def _icms(ncm, cest, data8, dt_ini):
    if len(ncm) != 8:
        return ''
    leg, _c, _b, _i = AS.legenda(ncm, data8, dt_ini, cest)
    return leg


def _piscofins(ncm, hoje):
    if len(ncm) != 8:
        return ''
    try:
        r = CN.pis_cofins(ncm, hoje)
    except Exception:  # noqa: BLE001
        return ''
    if r.get('achados'):
        return r['achados'][0].get('regime') or ''
    return 'Tributação básica' if r.get('basica') else 'Tributação básica'


def concluir(prep, suspeitos, tabela=None):
    tab, _f = CN._tabela(tabela)
    emp = prep.get('emp') or {}
    dt_ini = emp.get('dt_ini') or ''
    data8 = (dt_ini[4:8] + dt_ini[2:4] + dt_ini[:2]) if len(dt_ini) == 8 else ''
    try:
        hoje = date(int(dt_ini[4:8]), int(dt_ini[2:4]), 1)
    except ValueError:
        hoje = date.today()
    por_i = {it['i']: it for it in prep['itens']}
    out = {}
    for s in suspeitos or []:
        it = por_i.get(s.get('i'))
        if not it:
            continue
        sug = _so(s.get('ncm'))
        conf = s.get('conf') if s.get('conf') in ('alta', 'media') else 'media'
        motivo = str(s.get('motivo') or '').strip()[:300]
        if sug and (len(sug) != 8 or (tab and sug not in tab)):
            motivo += ' (o NCM sugerido não existe na tabela oficial e foi descartado: confira o produto)'
            sug, conf = '', 'media'
        if sug == it['ncm']:
            continue
        out[it['i']] = {'sug': sug, 'conf': conf, 'motivo': motivo}
    # NCM vazio / curto / inexistente: entra sempre
    for it in prep['itens']:
        if it['i'] in out:
            continue
        if not it['ncm']:
            out[it['i']] = {'sug': '', 'conf': 'alta', 'motivo': 'Produto sem NCM no cadastro.'}
        elif len(it['ncm']) != 8:
            out[it['i']] = {'sug': '', 'conf': 'alta', 'motivo': f"O NCM tem 8 dígitos; o cadastro traz {len(it['ncm'])}."}
        elif tab and not it['existe']:
            out[it['i']] = {'sug': '', 'conf': 'alta', 'motivo': 'Este NCM não existe na tabela NCM vigente (pode ter sido extinto ou estar digitado errado).'}

    linhas = []
    for i, s in out.items():
        it = por_i[i]
        ia, ib = _icms(it['ncm'], it['cest'], data8, dt_ini), _icms(s['sug'], '', data8, dt_ini)
        pa, pb = _piscofins(it['ncm'], hoje), _piscofins(s['sug'], hoje)
        muda = []
        if s['sug'] and ia and ib and ia != ib:
            muda.append(f'ICMS: {ia} → {ib}')
        if s['sug'] and pa and pb and pa != pb:
            muda.append(f'PIS/COFINS: {pa} → {pb}')
        if s['sug'] and muda:
            cat = 'muda'
        elif s['sug'] and s['conf'] == 'alta':
            cat = 'nao_combina'
        else:
            cat = 'conferir'
        linhas.append({'i': i, 'cod': it['cod'], 'desc': it['desc'], 'tipo': it['tipo'], 'usos': it['usos'], 'ncm': it['ncm'],
                       'ncm_desc': it.get('ncm_desc') or '', 'sug': s['sug'], 'sug_desc': CN._limpa(tab.get(s['sug'], '')) if (tab and s['sug']) else '',
                       'conf': s['conf'], 'motivo': s['motivo'], 'muda': muda, 'icms_atual': ia, 'cat': cat})
    ordem = {'muda': 0, 'nao_combina': 1, 'conferir': 2}
    linhas.sort(key=lambda l: (ordem[l['cat']], -l['usos'], l['desc']))
    tot = len(prep['itens'])
    return {'emp': {'nome': emp.get('nome', ''), 'cnpj': emp.get('cnpj', ''), 'dt_ini': dt_ini, 'dt_fin': emp.get('dt_fin', '')},
            'total': tot, 'linhas': linhas, 'por_cat': {c: sum(1 for l in linhas if l['cat'] == c) for c in ordem},
            'compativeis': tot - len(linhas), 'gerado': datetime.now().strftime('%d/%m/%Y %H:%M')}


def gerar_html(res, logo=''):
    dados = json.dumps(res, ensure_ascii=False).replace('</', '<\\/')
    lg = f'<img src="{logo}" alt="" class="lg">' if logo else ''
    return _HTML.replace('%%LOGO%%', lg).replace('%%DADOS%%', dados)


def gerar_xlsx(res, decisoes, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    rot = {'muda': 'Muda a tributação', 'nao_combina': 'Não combina', 'conferir': 'Para conferir'}
    dec = {str(k): v for k, v in (decisoes or {}).items()}
    wb = Workbook()
    ws = wb.active
    ws.title = 'NCM suspeito'
    ws.append(['Decisão', 'Situação', 'Código', 'Descrição do produto', 'Tipo (0200)', 'NCM no cadastro', 'Descrição do NCM',
               'NCM sugerido', 'Descrição do NCM sugerido', 'Confiança', 'Por quê', 'O que muda na tributação'])
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1B2350')
    nomes = {'ok': 'Confirmado', 'manter': 'Manter'}
    for l in res['linhas']:
        ws.append([nomes.get(dec.get(str(l['i'])), ''), rot[l['cat']], l['cod'], l['desc'], l['tipo'], fmt(l['ncm']), l['ncm_desc'],
                   fmt(l['sug']), l['sug_desc'], l['conf'], l['motivo'], ' · '.join(l['muda'])])
    for i, w in enumerate([12, 18, 12, 40, 9, 12, 40, 12, 40, 10, 60, 45]):
        ws.column_dimensions[chr(65 + i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical='top', wrap_text=c.column in (4, 7, 9, 11, 12))
    ws.freeze_panes = 'A2'
    wb.save(caminho)


_HTML = r'''<!DOCTYPE html><html lang="pt-br"><head><meta charset="utf-8"><title>NCM suspeito</title><style>
*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",system-ui,sans-serif;background:#f3f5fb;color:#1c2340}
.top{background:linear-gradient(120deg,#1b2350,#2c3a78);color:#fff;padding:20px 28px 66px;display:flex;gap:16px;align-items:center}
.top .lg{height:44px;background:#fff;border-radius:10px;padding:4px 7px}.top small{letter-spacing:.14em;font-weight:700;color:#ffb48f;font-size:11.5px}
.top h1{margin:4px 0 3px;font-size:22px}.top p{margin:0;color:#c8cdea;font-size:13px}
.wrap{padding:0 28px 28px;margin-top:-48px}.card{background:#fff;border-radius:14px;padding:16px 18px;box-shadow:0 4px 14px #1b235014;margin-bottom:14px;animation:sobe .5s both}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:14px}.k{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 4px 14px #1b235014;border-top:4px solid var(--c);animation:sobe .45s both}
.k span{font-size:12px;color:#6b7394;font-weight:600}.k b{display:block;font-size:25px;margin:4px 0 2px;font-variant-numeric:tabular-nums}.k i{font-style:normal;font-size:12px;color:#6b7394}
.priv{display:flex;gap:8px;align-items:center;background:#eef6ff;border:1px solid #c9ddff;color:#1e3a8a;border-radius:12px;padding:10px 14px;font-size:12.5px;margin-bottom:14px}
h3{margin:0 0 4px;font-size:15.5px}.sub{font-size:12.5px;color:#6b7394;margin-bottom:12px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:0 0 12px}.chip{font:600 12px "Segoe UI",sans-serif;padding:6px 12px;border-radius:99px;background:#eef1fa;color:#46507a;border:0;cursor:pointer}
.chip.on{background:#1b2350;color:#fff}.q{margin-left:auto;border:1px solid #d8dcea;border-radius:9px;padding:7px 10px;width:250px;font-size:12.5px;outline:0}
table{width:100%;border-collapse:collapse;font-size:12.8px}th{text-align:left;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:#6b7394;padding:9px 10px;border-bottom:1px solid #e6e9f3;background:#fafbff;position:sticky;top:0}
td{padding:10px;border-bottom:1px solid #f0f2f8;vertical-align:top}.mono{font-family:Consolas,monospace;font-weight:700}.mut{color:#6b7394;font-size:11.5px}
.pill{display:inline-block;font-size:11px;font-weight:700;border-radius:99px;padding:3px 9px}.alta{background:#fde2e2;color:#b42318}.media{background:#fff1d6;color:#9a5b00}
.why{color:#46507a;line-height:1.45;max-width:420px}.imp{display:block;margin-top:5px;font-size:12px;font-weight:700;color:#b42318}
.b{font:700 12px "Segoe UI",sans-serif;border-radius:9px;padding:6px 11px;border:1px solid #d8dcea;background:#fff;color:#1c2340;cursor:pointer;white-space:nowrap}
.b.pri{background:#0ea472;border-color:#0ea472;color:#fff}.b.sel{outline:3px solid #1b235033}
tr.ok td{background:#f2fbf6}tr.manter td{opacity:.55}.vazio{padding:30px;text-align:center;color:#6b7394}
@keyframes sobe{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.card,.k{animation:none}}
</style></head><body>
<div class="top">%%LOGO%%<div><small>FISCAL · CADASTRO DE PRODUTOS</small><h1>NCM suspeito no cadastro</h1><p id="sub"></p></div></div>
<div class="wrap"><div class="kpis" id="kpis"></div>
<div class="priv">🔒 Para a análise foram só a <b>&nbsp;descrição do produto e o NCM&nbsp;</b>. Nome e CNPJ da empresa não saíram do computador.</div>
<div class="card"><h3>Produtos com NCM suspeito</h3><div class="sub">Todo NCM sugerido foi conferido na tabela NCM oficial. Nada é alterado sozinho: marque <b>Confirmar</b> ou <b>Manter</b>; a planilha (Exportar Excel) sai com a sua decisão, para acertar o cadastro no Domínio.</div>
<div class="bar" id="bar"></div><div style="max-height:calc(100vh - 360px);overflow:auto"><table><thead><tr><th>Produto</th><th>NCM no cadastro</th><th>NCM sugerido</th><th>Confiança</th><th>Por quê</th><th></th></tr></thead><tbody id="tb"></tbody></table></div></div></div>
<script>
const D=%%DADOS%%;const $=s=>document.querySelector(s);
const e=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const n=v=>(+v||0).toLocaleString('pt-BR');const f=x=>x&&x.length===8?x.slice(0,4)+'.'+x.slice(4,6)+'.'+x.slice(6):(x||'—');
const ROT={muda:'Mudam a tributação',nao_combina:'Não combinam',conferir:'Para conferir'};
const DEC={};window.__decisoes=()=>DEC;
const dt=s=>s&&s.length===8?s.slice(2,4)+'/'+s.slice(4):'';
$('#sub').textContent=`${D.emp.nome?D.emp.nome+' · ':''}SPED Fiscal ${dt(D.emp.dt_ini)} · ${n(D.total)} produtos no 0200`;
const K=[['Produtos analisados',D.total,'registro 0200 do SPED','#1b2350'],['NCM que não combina',(D.por_cat.muda||0)+(D.por_cat.nao_combina||0),`${n(D.por_cat.muda||0)} mudam a tributação`,'#d93025'],
 ['Para conferir',D.por_cat.conferir||0,'descrição genérica ou sem sugestão','#f29900'],['NCM compatível',D.compativeis,D.total?`${(100*D.compativeis/D.total).toLocaleString('pt-BR',{maximumFractionDigits:1})}% do cadastro`:'','#0f9d58']];
$('#kpis').innerHTML=K.map(([t,v,s,c],i)=>`<div class="k" style="--c:${c};animation-delay:${i*.06}s"><span>${t}</span><b data-v="${v}">0</b><i>${e(s)}</i></div>`).join('');
const t0=performance.now();const bs=[...document.querySelectorAll('.k b')];
(function sobe(now){const k=Math.min(1,(now-t0)/900),q=1-Math.pow(1-k,3);bs.forEach(b=>b.textContent=n(Math.round(+b.dataset.v*q)));if(k<1)requestAnimationFrame(sobe);})(t0);
let filtro='',busca='';const cats=['muda','nao_combina','conferir'].filter(c=>D.por_cat[c]);
$('#bar').innerHTML=`<button class="chip on" data-f="">Todos (${n(D.linhas.length)})</button>`+cats.map(c=>`<button class="chip" data-f="${c}">${ROT[c]} (${n(D.por_cat[c])})</button>`).join('')+'<input class="q" id="q" placeholder="Buscar produto, código ou NCM">';
function desenha(){const L=D.linhas.filter(l=>(!filtro||l.cat===filtro)&&(!busca||`${l.cod} ${l.desc} ${l.ncm} ${l.sug}`.toLowerCase().includes(busca)));
 $('#tb').innerHTML=L.map(l=>`<tr class="${DEC[l.i]||''}" data-i="${l.i}"><td><b>${e(l.desc)}</b><div class="mut">cód. ${e(l.cod)}${l.usos?` · ${n(l.usos)} lançamento(s) no mês`:''}</div></td>
 <td><span class="mono">${f(l.ncm)}</span><div class="mut">${e((l.ncm_desc||'').slice(0,70))}</div></td><td><span class="mono">${f(l.sug)}</span><div class="mut">${e((l.sug_desc||'').slice(0,70))}</div></td>
 <td><span class="pill ${l.conf}">${l.conf==='alta'?'alta':'conferir'}</span></td>
 <td class="why">${e(l.motivo)}${l.muda.length?`<span class="imp">Muda a tributação: ${e(l.muda.join(' · '))}</span>`:''}</td>
 <td>${l.sug?`<button class="b pri${DEC[l.i]==='ok'?' sel':''}" data-d="ok">Confirmar</button> `:''}<button class="b${DEC[l.i]==='manter'?' sel':''}" data-d="manter">Manter</button></td></tr>`).join('')
 +(L.length?'':`<tr><td colspan="6" class="vazio">${D.linhas.length?'Nada com esse filtro.':'Nenhum NCM suspeito: o cadastro está compatível.'}</td></tr>`);
 document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('on',x.dataset.f===filtro));
 document.querySelectorAll('[data-d]').forEach(b=>b.onclick=()=>{const i=b.closest('tr').dataset.i;DEC[i]=DEC[i]===b.dataset.d?undefined:b.dataset.d;if(!DEC[i])delete DEC[i];desenha();});}
document.querySelectorAll('.chip').forEach(x=>x.onclick=()=>{filtro=x.dataset.f;desenha();});
$('#q').oninput=ev=>{busca=ev.target.value.trim().toLowerCase();desenha();};desenha();
</script></body></html>'''


def main_cli(argv):
    def opt(nm):
        return argv[argv.index(nm) + 1] if nm in argv and argv.index(nm) + 1 < len(argv) else None
    js = opt('--json')
    fase = opt('--fase') or 'preparar'
    try:
        if fase == 'preparar':
            from fiscal_core import _read_text
            out = preparar(_read_text(opt('--sped')), opt('--tabela'))
        elif fase == 'concluir':
            with open(opt('--entrada'), encoding='utf-8') as fh:
                ent = json.load(fh)
            out = concluir(ent['prep'], ent.get('suspeitos') or [], opt('--tabela'))
            if opt('--html'):
                logo = ''
                try:
                    import __main__ as _m
                    logo = _m._logo_uri() if hasattr(_m, '_logo_uri') else ''
                except Exception:  # noqa: BLE001
                    pass
                with open(opt('--html'), 'w', encoding='utf-8') as fh:
                    fh.write(gerar_html(out, logo))
        elif fase == 'xlsx':
            with open(opt('--entrada'), encoding='utf-8') as fh:
                ent = json.load(fh)
            gerar_xlsx(ent['res'], ent.get('decisoes') or {}, opt('--xlsx'))
            out = {'ok': True}
        else:
            raise ValueError('fase inválida')
    except Exception as e:  # noqa: BLE001
        out = {'erro': str(e)}
    if js:
        with open(js, 'w', encoding='utf-8') as fh:
            json.dump(out, fh, ensure_ascii=False)
    return 0 if 'erro' not in out else 1


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
