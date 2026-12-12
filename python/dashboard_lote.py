"""Dashboard (SPED) em lote — vários SPED Fiscal (meses e filiais da mesma empresa) num dashboard só.

Por enquanto só o Admin usa (a equipe continua com o dashboard de um arquivo).

Regras:
  - Fica a empresa (raiz do CNPJ, 8 dígitos) com mais arquivos; arquivo de outra raiz é deixado de fora, com aviso.
  - Mesmo estabelecimento e mesma competência em dois arquivos: fica o substituto (COD_FIN = 1 no 0000); empate,
    o arquivo modificado por último. Sempre com aviso.
  - Faturamento = CFOPs de venda; compras = CFOPs de compra para revenda/industrialização (as mesmas regras do
    dashboard de um arquivo). Transferências entre estabelecimentos (x151, x152, x153, x408, x409, x552, x557,
    x658, x659) já ficam fora dos dois; aparecem num quadro à parte, com saídas × entradas.
  - Cada IE apura o próprio ICMS: o consolidado soma o ICMS a recolher de cada uma; o saldo credor fica por IE e
    não abate o imposto de outra.
  - Mês sem arquivo de um estabelecimento (entre o primeiro e o último mês do lote) aparece como falta.
"""
import json
import os
import re
from datetime import datetime

_TRANSF = {'151', '152', '153', '408', '409', '552', '557', '658', '659'}


def _so(s):
    return re.sub(r'\D', '', str(s or ''))


def _comp(periodo_ini):
    p = (periodo_ini or '').split('/')
    return f'{p[2]}-{p[1]}' if len(p) == 3 else ''


def _r2(v):
    return round(float(v or 0), 2)


def _curto(nome, n=48):
    return nome if len(nome) <= n else nome[:n - 14] + '…' + nome[-13:]


def _ler(caminho, parse_sped):
    d = parse_sped(caminho)
    emp = d.get('empresa') or {}
    ap = d.get('apuracao') or {}
    cnpj = _so(emp.get('cnpj'))
    vc = {r['cfop']: _r2(r['valor']) for r in (d.get('vendas_cfop') or [])}
    cc = {r['cfop']: _r2(r['valor']) for r in (d.get('compras_cfop') or [])}
    desc = {r['cfop']: r.get('desc') or '' for r in (d.get('vendas_cfop') or []) + (d.get('compras_cfop') or [])}
    ts = sum(v for c, v in vc.items() if c[:1] in '567' and c[1:] in _TRANSF)
    te = sum(v for c, v in cc.items() if c[:1] in '123' and c[1:] in _TRANSF)
    # fornecedor da mesma empresa (matriz/filial mandando mercadoria) é transferência, não compra: fica fora do ranking
    forn = sorted((f for f in (d.get('fornecedores_todos') or d.get('top_fornecedores') or []) if _so(f.get('cnpj'))[:8] != cnpj[:8]),
                  key=lambda r: -r['valor'])[:60]
    aj = {}
    for a in (d.get('ajustes_e111') or []) + (d.get('ajustes_doc') or []):
        k = a['codigo']
        x = aj.setdefault(k, [k, a.get('descricao') or '', a.get('natureza') or '', 0.0])
        x[3] += float(a.get('valor') or 0)
    try:
        mt = os.path.getmtime(caminho)
    except OSError:
        mt = 0
    return {
        'arq': _curto(os.path.basename(caminho)), 'mtime': mt,
        'cnpj': cnpj, 'raiz': cnpj[:8], 'nome': emp.get('empresa') or '', 'ie': emp.get('ie') or '', 'uf': emp.get('uf') or '',
        'c': _comp(emp.get('periodo_ini')), 'fin': emp.get('cod_fin') or '0',
        'fat': _r2(d.get('faturamento_bruto')), 'devv': _r2(d.get('dev_vendas')),
        'comp': _r2(d.get('entradas_brutas')), 'devc': _r2(d.get('dev_compras')),
        'uso': _r2(d.get('uso_consumo')), 'imob': _r2(d.get('imobilizado')),
        'deb': _r2(ap.get('debitos')), 'cred': _r2(ap.get('creditos')),
        'ajd': _r2((ap.get('ajuste_debitos') or 0) + (ap.get('ajuste_debitos_doc') or 0) + (ap.get('estornos_cred') or 0) + (ap.get('deb_esp') or 0)),
        'ajc': _r2((ap.get('ajuste_creditos') or 0) + (ap.get('ajuste_creditos_doc') or 0) + (ap.get('estornos_deb') or 0)),
        'ded': _r2(ap.get('deducoes')), 'sant': _r2(ap.get('saldo_credor_ant')),
        'rec': _r2(ap.get('icms_recolher')), 'scred': _r2(ap.get('saldo_credor_transp')),
        'vaf': _r2(d.get('valor_adicionado')), 'ts': _r2(ts), 'te': _r2(te),
        'vc': vc, 'cc': cc, 'desc': desc,
        'fo': [[f.get('nome') or '', _so(f.get('cnpj')), _r2(f.get('valor'))] for f in forn],
        'aj': [[k, x[1], x[2], _r2(x[3])] for k, x in aj.items() if x[3]],
    }


def _meses(ini, fim):
    y, m = int(ini[:4]), int(ini[5:])
    out = []
    while (y, m) <= (int(fim[:4]), int(fim[5:])):
        out.append(f'{y:04d}-{m:02d}')
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


_MES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']


def _rot_comp(c):
    return f'{_MES[int(c[5:]) - 1]}/{c[:4]}'


def montar(caminhos, parse_sped):
    avisos = []
    lidos = []
    for c in caminhos:
        try:
            r = _ler(c, parse_sped)
        except Exception as e:  # noqa: BLE001 — arquivo que não é SPED ou está corrompido
            avisos.append({'tipo': 'erro', 'txt': f'{_curto(os.path.basename(c))}: não consegui ler ({str(e)[:80]})'})
            continue
        if len(r['cnpj']) != 14 or not r['c']:
            avisos.append({'tipo': 'erro', 'txt': f'{_curto(os.path.basename(c))}: não parece um SPED Fiscal (sem CNPJ ou período no registro 0000)'})
            continue
        lidos.append(r)
    if not lidos:
        raise ValueError('Nenhum arquivo do SPED Fiscal foi lido.')

    # a empresa: a raiz com mais arquivos
    cont = {}
    for r in lidos:
        cont[r['raiz']] = cont.get(r['raiz'], 0) + 1
    raiz = max(cont, key=lambda k: (cont[k], k))
    fora = [r for r in lidos if r['raiz'] != raiz]
    for r in fora:
        avisos.append({'tipo': 'info', 'txt': f'{r["arq"]}: outra empresa ({r["nome"]}) — deixado de fora'})
    lidos = [r for r in lidos if r['raiz'] == raiz]

    # mesmo estabelecimento e competência: fica o substituto; empate, o mais recente
    por = {}
    for r in lidos:
        k = (r['cnpj'], r['c'])
        if k not in por:
            por[k] = r
            continue
        a = por[k]
        fica = max((a, r), key=lambda x: (x['fin'] == '1', x['mtime']))
        sai = r if fica is a else a
        por[k] = fica
        motivo = 'o substituto (retificador)' if fica['fin'] == '1' and sai['fin'] != '1' else 'o mais recente'
        avisos.append({'tipo': 'aviso', 'txt': f'{_rot_comp(r["c"])} do CNPJ {r["cnpj"][8:12]}: dois arquivos — usado {motivo} ({fica["arq"]}), deixado de fora {sai["arq"]}'})
    regs = sorted(por.values(), key=lambda r: (r['cnpj'], r['c']))

    # estabelecimentos (matriz primeiro)
    cnpjs = sorted({r['cnpj'] for r in regs}, key=lambda c: (c[8:12] != '0001', c))
    estabs = []
    for c in cnpjs:
        ult = [r for r in regs if r['cnpj'] == c][-1]
        estabs.append({'cnpj': c, 'rot': ('Matriz ' if c[8:12] == '0001' else 'Filial ') + c[8:12], 'nome': ult['nome'], 'ie': ult['ie'], 'uf': ult['uf']})
    idx = {e['cnpj']: i for i, e in enumerate(estabs)}

    comps = sorted({r['c'] for r in regs})
    todos = _meses(comps[0], comps[-1])
    tem = {(r['cnpj'], r['c']) for r in regs}
    faltas = []
    for e in estabs:
        mes_e = [c for c in todos if (e['cnpj'], c) in tem]
        if not mes_e:
            continue
        for c in todos:
            if c >= mes_e[0] and c <= mes_e[-1] and (e['cnpj'], c) not in tem:
                faltas.append([idx[e['cnpj']], c])
                avisos.append({'tipo': 'falta', 'txt': f'Falta: {e["rot"]} · {_rot_comp(c)}'})

    desc = {}
    linhas = []
    for r in regs:
        desc.update({k: v for k, v in r['desc'].items() if v})
        x = {k: v for k, v in r.items() if k not in ('cnpj', 'raiz', 'nome', 'ie', 'uf', 'desc', 'mtime', 'fin')}
        x['e'] = idx[r['cnpj']]
        linhas.append(x)

    nome = next((e['nome'] for e in estabs if e['cnpj'][8:12] == '0001'), estabs[0]['nome'])
    resumo = {'arquivos': len(caminhos), 'usados': len(regs), 'estabs': len(estabs), 'comps': len(todos),
              'empresa': nome, 'raiz': raiz, 'de': todos[0], 'ate': todos[-1]}
    return {'resumo': resumo, 'estabs': estabs, 'meses': todos, 'linhas': linhas, 'faltas': faltas, 'desc': desc,
            'avisos': avisos, 'gerado': datetime.now().strftime('%d/%m/%Y %H:%M')}


def _esc(s):
    return str(s or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def gerar_html(d, logo=''):
    dados = json.dumps(d, ensure_ascii=False).replace('</', '<\\/')
    r = d['resumo']
    titulo = f'{_esc(r["empresa"])} · {r["estabs"]} estabelecimento{"s" if r["estabs"] > 1 else ""}'
    logo_tag = f'<img class="logo" src="{logo}" alt="">' if logo else ''
    return _HTML.replace('%%TITULO%%', titulo).replace('%%LOGO%%', logo_tag).replace('%%DADOS%%', dados)


_HTML = r'''<!DOCTYPE html><html lang="pt-br"><head><meta charset="utf-8"><title>Dashboard consolidado</title><style>
*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",system-ui,sans-serif;background:#f3f5fb;color:#1c2340}
.top{background:linear-gradient(120deg,#1b2350,#2c3a78);color:#fff;padding:22px 30px 70px;display:flex;gap:18px;align-items:center}
.top .logo{height:46px;background:#fff;border-radius:10px;padding:5px 8px}.top small{letter-spacing:.14em;font-weight:700;color:#ffb48f;font-size:12px}
.top h1{margin:5px 0 4px;font-size:24px}.top p{margin:0;color:#c8cdea;font-size:13.5px}
.wrap{padding:0 30px 30px;margin-top:-50px}.card{background:#fff;border-radius:14px;padding:16px 18px;box-shadow:0 4px 14px #1b235014}
.imp{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:14px}.imp b{font-size:14px;margin-right:4px}
.pill{font-size:12px;font-weight:600;padding:5px 11px;border-radius:99px;background:#eef1fa;color:#46507a}
.pill.ok{background:#dcf5e8;color:#0d7a45}.pill.aviso{background:#fff1d6;color:#9a5b00}.pill.falta,.pill.erro{background:#fde2e2;color:#b42318}
.fil{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin:0 0 14px}.fil label{font-size:12px;font-weight:700;color:#7a83a6;letter-spacing:.06em}
.seg{display:flex;flex-wrap:wrap;background:#fff;border-radius:11px;padding:4px;box-shadow:0 4px 14px #1b235014}
.seg button{font:600 13px "Segoe UI",system-ui,sans-serif;padding:7px 13px;border-radius:8px;color:#46507a;background:none;border:0;cursor:pointer}
.seg button.on{background:#1b2350;color:#fff}select.per{font:600 13px "Segoe UI",system-ui,sans-serif;padding:8px 10px;border-radius:10px;border:1px solid #dfe3ef;background:#fff;color:#1c2340}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:14px}.k{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 4px 14px #1b235014}
.k span{font-size:12px;color:#6b7394;font-weight:600}.k b{display:block;font-size:23px;margin:4px 0 2px;font-variant-numeric:tabular-nums}.k i{font-style:normal;font-size:12px;color:#6b7394}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:14px}h3{margin:0 0 2px;font-size:15px}.sub{font-size:12px;color:#6b7394;margin-bottom:8px}
.lgs{display:flex;gap:14px;flex-wrap:wrap;margin:4px 0 6px}.lg{font-size:12px;color:#46507a;display:flex;align-items:center;gap:6px}.lg i{width:10px;height:10px;border-radius:3px;display:inline-block}
table{width:100%;border-collapse:collapse;font-size:12.8px}th{text-align:left;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:#6b7394;padding:8px;border-bottom:1px solid #e6e9f3}
td{padding:8px;border-bottom:1px solid #f0f2f8}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.tot td{font-weight:700;background:#fafbff}
.dot{width:9px;height:9px;border-radius:3px;display:inline-block;margin-right:7px}
.tr{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-top:6px}.tr div{background:#fafbff;border:1px solid #edf0f8;border-radius:10px;padding:10px 12px;font-size:12.5px}.tr b{display:block;font-size:17px;margin-top:2px}
.bar{position:relative;height:8px;background:#eef1fa;border-radius:4px;margin-top:4px}.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:4px}
.tip{position:fixed;pointer-events:none;background:#1b2350;color:#fff;font-size:12px;padding:8px 10px;border-radius:9px;box-shadow:0 6px 18px #0004;display:none;z-index:9;line-height:1.5}
.vazio{color:#7a83a6;font-size:13px;padding:10px 0}.neg{color:#0d7a45}.pos{color:#b42318}
.rod{font-size:11.5px;color:#7a83a6;margin-top:6px}
@media print{body{background:#fff}.so-tela{display:none!important}.card,.k{box-shadow:none;border:1px solid #e6e9f3}.two,.kpis,.card{break-inside:avoid}}
</style></head><body>
<div class="top">%%LOGO%%<div><small>DASHBOARD (SPED) · CONSOLIDADO</small><h1>%%TITULO%%</h1><p id="sub"></p></div></div>
<div class="wrap">
<div class="card imp so-tela" id="imp"></div>
<div class="fil so-tela"><label>ESTABELECIMENTO</label><div class="seg" id="fEst"></div><label>PERÍODO</label><select class="per" id="fPer"></select></div>
<div class="kpis" id="kpis"></div>
<div class="two"><div class="card"><h3>Faturamento por mês</h3><div class="sub" id="s1"></div><div class="lgs" id="lg1"></div><div id="g1"></div></div>
<div class="card"><h3>ICMS a recolher por mês</h3><div class="sub">cada IE apura o seu</div><div class="lgs" id="lg2"></div><div id="g2"></div></div></div>
<div class="two"><div class="card"><h3>Comparativo dos estabelecimentos</h3><div class="sub" id="s3"></div><div id="t3"></div></div>
<div class="card"><h3>Transferências entre os estabelecimentos</h3><div class="sub">ficam fora do faturamento e das compras (senão contariam duas vezes)</div><div id="t4"></div></div></div>
<div class="two"><div class="card"><h3>Apuração do ICMS somada</h3><div class="sub" id="s5"></div><div id="t5"></div></div>
<div class="card"><h3>Ajustes da apuração</h3><div class="sub">vermelho soma ao imposto · verde abate</div><div id="t6"></div></div></div>
<div class="two"><div class="card"><h3>Saídas por CFOP</h3><div class="sub">as maiores do período</div><div id="t7"></div></div>
<div class="card"><h3>Entradas por CFOP</h3><div class="sub">as maiores do período</div><div id="t8"></div></div></div>
<div class="card"><h3>Maiores fornecedores</h3><div class="sub">soma das entradas do período · sem a própria empresa (transferências)</div><div id="t9"></div></div>
<div class="rod" id="rod"></div>
</div><div class="tip" id="tip"></div>
<script>
const D = %%DADOS%%;
const COR = ['#2E6FDE', '#E8632B', '#1A9E7A', '#8B5CF6', '#D9367A', '#0EA5C6', '#B7791F', '#4B5563'];
const MES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
const F = Object.assign({ est: -1, per: 'tudo' }, window.__FILTRO || {});
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const brl = (v) => (+v || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const cur = (v) => { v = +v || 0; const a = Math.abs(v); return 'R$ ' + (a >= 1e6 ? (v / 1e6).toLocaleString('pt-BR', { maximumFractionDigits: 2 }) + ' mi' : a >= 1e3 ? (v / 1e3).toLocaleString('pt-BR', { maximumFractionDigits: 1 }) + ' mil' : brl(v)); };
const cur0 = (v) => cur(v).replace('R$ ', '');
const pct = (a, b) => (b ? (a / b * 100) : 0).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + '%';
const rc = (c) => MES[+c.slice(5) - 1] + '/' + c.slice(0, 4);
const corE = (i) => COR[i % COR.length];

function periodos() {
  const ms = D.meses, out = [['tudo', 'Todo o período · ' + rc(ms[0]) + ' a ' + rc(ms[ms.length - 1])]];
  const anos = [...new Set(ms.map((m) => m.slice(0, 4)))];
  if (anos.length > 1) anos.forEach((a) => out.push(['A' + a, 'Ano de ' + a]));
  const tri = [...new Set(ms.map((m) => m.slice(0, 4) + '-T' + Math.ceil(+m.slice(5) / 3)))];
  if (tri.length > 1) tri.forEach((t) => out.push([t, t.slice(6, 7) + 'º trimestre de ' + t.slice(0, 4)]));
  ms.forEach((m) => out.push([m, rc(m)]));
  return out;
}
function noPer(c) {
  const p = F.per; if (p === 'tudo') return true;
  if (p[0] === 'A') return c.slice(0, 4) === p.slice(1);
  if (p.includes('-T')) return c.slice(0, 4) === p.slice(0, 4) && Math.ceil(+c.slice(5) / 3) === +p.slice(6);
  return c === p;
}
const linhas = () => D.linhas.filter((l) => (F.est < 0 || l.e === F.est) && noPer(l.c));
const soma = (ls, k) => ls.reduce((s, l) => s + (+l[k] || 0), 0);
function saldoFinal(ls) {          // saldo credor do último mês do período, por IE (não compensa entre IEs)
  const ult = {}; ls.forEach((l) => { if (!ult[l.e] || l.c > ult[l.e].c) ult[l.e] = l; });
  return Object.values(ult).filter((l) => l.scred > 0).map((l) => ({ e: l.e, v: l.scred, c: l.c }));
}

function tela() {
  const R = D.resumo;
  $('#sub').textContent = `${R.estabs > 1 ? 'Matriz e filiais (mesma raiz de CNPJ)' : 'Um estabelecimento'} · ${rc(R.de)} a ${rc(R.ate)} · ${F.est < 0 ? 'consolidado' : D.estabs[F.est].rot} · ${(periodos().find((p) => p[0] === F.per) || ['', ''])[1]}`;
  const av = D.avisos.map((a) => `<span class="pill ${a.tipo}">${esc(a.txt)}</span>`).join('');
  $('#imp').innerHTML = `<b>Importação em lote</b><span class="pill ok">${R.usados} arquivo${R.usados > 1 ? 's' : ''} usado${R.usados > 1 ? 's' : ''} de ${R.arquivos}</span><span class="pill">${R.estabs} estabelecimento${R.estabs > 1 ? 's' : ''}</span><span class="pill">${R.comps} competência${R.comps > 1 ? 's' : ''}</span>${av}`;
  $('#fEst').innerHTML = (D.estabs.length > 1 ? `<button data-e="-1" class="${F.est < 0 ? 'on' : ''}">Consolidado</button>` : '') + D.estabs.map((e, i) => `<button data-e="${i}" class="${F.est === i || D.estabs.length === 1 ? 'on' : ''}" title="CNPJ ${esc(e.cnpj)} · IE ${esc(e.ie)}">${esc(e.rot)}</button>`).join('');
  $('#fPer').innerHTML = periodos().map((p) => `<option value="${p[0]}" ${p[0] === F.per ? 'selected' : ''}>${esc(p[1])}</option>`).join('');

  const ls = linhas(), fat = soma(ls, 'fat'), comp = soma(ls, 'comp'), rec = soma(ls, 'rec'), sf = saldoFinal(ls), sfv = sf.reduce((s, x) => s + x.v, 0);
  $('#kpis').innerHTML = [
    ['Faturamento', cur(fat), 'vendas · sem transferências entre filiais'],
    ['Compras', cur(comp), 'para revenda/industrialização · sem transferências'],
    ['ICMS a recolher', cur(rec), F.est < 0 && D.estabs.length > 1 ? 'soma do que cada IE apurou' : 'apurado no período'],
    ['Saldo credor ao final', cur(sfv), sf.length ? sf.map((x) => D.estabs[x.e].rot).join(', ') + (D.estabs.length > 1 ? ' · não abate de outra IE' : '') : 'nenhum'],
    ['Alíquota efetiva', pct(rec, fat), 'ICMS a recolher ÷ faturamento'],
  ].map((k) => `<div class="k"><span>${k[0]}</span><b>${k[1]}</b><i>${esc(k[2])}</i></div>`).join('');

  const ests = F.est < 0 ? D.estabs.map((_, i) => i) : [F.est];
  const leg = ests.map((i) => `<span class="lg"><i style="background:${corE(i)}"></i>${esc(D.estabs[i].rot)}</span>`).join('');
  $('#lg1').innerHTML = leg; $('#lg2').innerHTML = leg;
  $('#s1').textContent = 'por estabelecimento, sem transferências' + (D.faltas.length ? ' · ⚠ mês sem arquivo' : '');
  $('#g1').innerHTML = grafico('fat', ests); $('#g2').innerHTML = grafico('rec', ests);

  // comparativo
  $('#s3').textContent = (periodos().find((p) => p[0] === F.per) || ['', ''])[1];
  const lsP = D.linhas.filter((l) => noPer(l.c));
  const lin = D.estabs.map((e, i) => { const x = lsP.filter((l) => l.e === i); const s = saldoFinal(x).reduce((a, b) => a + b.v, 0);
    return { i, fat: soma(x, 'fat'), comp: soma(x, 'comp'), rec: soma(x, 'rec'), vaf: soma(x, 'vaf'), scred: s, n: x.length }; });
  const T = lin.reduce((a, b) => ({ fat: a.fat + b.fat, comp: a.comp + b.comp, rec: a.rec + b.rec, vaf: a.vaf + b.vaf, scred: a.scred + b.scred }), { fat: 0, comp: 0, rec: 0, vaf: 0, scred: 0 });
  $('#t3').innerHTML = `<table><thead><tr><th>Estabelecimento</th><th class="n">Faturamento</th><th class="n">Compras</th><th class="n">ICMS a recolher</th><th class="n">Alíq. efetiva</th><th class="n">VAF</th><th class="n">Saldo credor</th></tr></thead><tbody>`
    + lin.map((x) => `<tr style="${F.est >= 0 && F.est !== x.i ? 'opacity:.45' : ''}"><td><span class="dot" style="background:${corE(x.i)}"></span>${esc(D.estabs[x.i].rot)}${x.n ? '' : ' <span style="color:#b42318">(sem arquivo)</span>'}</td><td class="n">${cur0(x.fat)}</td><td class="n">${cur0(x.comp)}</td><td class="n">${cur0(x.rec)}</td><td class="n">${pct(x.rec, x.fat)}</td><td class="n">${cur0(x.vaf)}</td><td class="n">${cur0(x.scred)}</td></tr>`).join('')
    + (D.estabs.length > 1 ? `<tr class="tot"><td>Consolidado</td><td class="n">${cur0(T.fat)}</td><td class="n">${cur0(T.comp)}</td><td class="n">${cur0(T.rec)}</td><td class="n">${pct(T.rec, T.fat)}</td><td class="n">${cur0(T.vaf)}</td><td class="n">${cur0(T.scred)}</td></tr>` : '')
    + `</tbody></table><div class="rod">Faturamento e compras de cada estabelecimento já sem as transferências entre eles, então o consolidado é a soma. O saldo credor fica com cada IE.</div>`;

  // transferências
  const ts = soma(ls, 'ts'), te = soma(ls, 'te'), dif = ts - te;
  $('#t4').innerHTML = (ts || te) ? `<div class="tr"><div>Saídas em transferência<br><span style="color:#6b7394">CFOP 5152, 6152, 5409…</span><b>R$ ${brl(ts)}</b></div><div>Entradas em transferência<br><span style="color:#6b7394">CFOP 1152, 2152, 1409…</span><b>R$ ${brl(te)}</b></div>`
    + `<div>Diferença<br><span style="color:#6b7394">${F.est >= 0 ? 'um estabelecimento só: saídas e entradas não precisam bater' : Math.abs(dif) < 1 ? 'saídas e entradas batem' : 'nota em trânsito, faltando ou de outra empresa'}</span><b style="color:${F.est < 0 && Math.abs(dif) >= 1 ? '#9a5b00' : '#1c2340'}">R$ ${brl(dif)}</b></div></div>`
    : '<div class="vazio">Nenhuma transferência no período.</div>';

  // apuração
  const ap = [['Débitos do ICMS', soma(ls, 'deb'), 'pos'], ['Ajustes que somam ao imposto', soma(ls, 'ajd'), 'pos'], ['Créditos do ICMS', -soma(ls, 'cred'), 'neg'],
    ['Ajustes que abatem', -soma(ls, 'ajc'), 'neg'], ['Saldo credor que veio do mês anterior', -soma(ls.filter((l) => !ls.some((o) => o.e === l.e && o.c < l.c)), 'sant'), 'neg'], ['Deduções', -soma(ls, 'ded'), 'neg']];
  $('#s5').textContent = 'do período escolhido' + (F.est < 0 && D.estabs.length > 1 ? ' · soma das IEs' : '');
  $('#t5').innerHTML = `<table><tbody>${ap.map((a) => `<tr><td>${a[0]}</td><td class="n ${a[2]}">${a[1] < 0 ? '− ' : ''}${brl(Math.abs(a[1]))}</td></tr>`).join('')}<tr class="tot"><td>ICMS a recolher</td><td class="n">${brl(rec)}</td></tr><tr><td>Saldo credor ao final (por IE)</td><td class="n">${brl(sfv)}</td></tr></tbody></table>`;

  // ajustes
  const aj = {}; ls.forEach((l) => (l.aj || []).forEach((a) => { const x = aj[a[0]] = aj[a[0]] || { c: a[0], d: a[1], n: a[2], v: 0 }; x.v += a[3]; }));
  const ajs = Object.values(aj).sort((a, b) => b.v - a.v).slice(0, 12);
  $('#t6').innerHTML = ajs.length ? `<table><thead><tr><th>Código</th><th>Descrição</th><th class="n">Valor</th></tr></thead><tbody>${ajs.map((a) => `<tr><td>${esc(a.c)}</td><td>${esc(a.d).slice(0, 70)}</td><td class="n ${a.n === 'debito' ? 'pos' : 'neg'}">${brl(a.v)}</td></tr>`).join('')}</tbody></table>` : '<div class="vazio">Nenhum ajuste no período.</div>';

  $('#t7').innerHTML = cfops(ls, 'vc'); $('#t8').innerHTML = cfops(ls, 'cc');
  const fo = {}; ls.forEach((l) => (l.fo || []).forEach((f) => { const k = f[1] || f[0]; const x = fo[k] = fo[k] || { n: f[0], c: f[1], v: 0 }; x.v += f[2]; }));
  const fos = Object.values(fo).sort((a, b) => b.v - a.v).slice(0, 10), mx = fos.length ? fos[0].v : 1;
  $('#t9').innerHTML = fos.length ? `<table><tbody>${fos.map((f, i) => `<tr><td style="width:28px;color:#7a83a6">${i + 1}</td><td>${esc(f.n)}<div class="bar"><i style="width:${(f.v / mx * 100).toFixed(1)}%;background:#2E6FDE"></i></div></td><td class="n">${brl(f.v)}</td><td class="n" style="color:#7a83a6">${pct(f.v, comp + soma(ls, 'uso') + soma(ls, 'imob') + te)}</td></tr>`).join('')}</tbody></table>` : '<div class="vazio">Sem entradas no período.</div>';
  $('#rod').textContent = `Gerado pelo FiscoCont+ em ${D.gerado} a partir dos arquivos do SPED Fiscal (EFD ICMS/IPI).`;
  ligar();
}

function cfops(ls, k) {
  const m = {}; ls.forEach((l) => Object.entries(l[k] || {}).forEach(([c, v]) => { m[c] = (m[c] || 0) + v; }));
  const top = Object.entries(m).sort((a, b) => b[1] - a[1]).slice(0, 10), tot = Object.values(m).reduce((a, b) => a + b, 0);
  if (!top.length) return '<div class="vazio">Sem movimento no período.</div>';
  return `<table><thead><tr><th>CFOP</th><th>Descrição</th><th class="n">Valor</th><th class="n">%</th></tr></thead><tbody>${top.map(([c, v]) => `<tr><td><b>${c}</b>${_TR.has(c.slice(1)) ? ' <span style="font-size:10.5px;color:#9a5b00">transf.</span>' : ''}</td><td>${esc((D.desc[c] || '').slice(0, 60))}</td><td class="n">${brl(v)}</td><td class="n" style="color:#7a83a6">${pct(v, tot)}</td></tr>`).join('')}</tbody></table>`;
}
const _TR = new Set(['151', '152', '153', '408', '409', '552', '557', '658', '659']);

function grafico(k, ests) {
  const ms = D.meses, W = 640, H = 190, n = ms.length, g = W / n, bw = Math.min(46, g * 0.6);
  const tot = ms.map((m) => ests.reduce((s, i) => s + D.linhas.filter((l) => l.e === i && l.c === m).reduce((a, l) => a + (+l[k] || 0), 0), 0));
  let mx = Math.max(1, ...tot); const p = Math.pow(10, Math.floor(Math.log10(mx))); mx = Math.ceil(mx / p) * p;
  const out = [];
  for (let t = 0; t <= 4; t++) { const v = mx * t / 4, y = H - v / mx * H;
    out.push(`<line x1="0" x2="${W}" y1="${y}" y2="${y}" stroke="#e8ebf3"/><text x="-8" y="${y + 4}" text-anchor="end" font-size="11" fill="#7a83a6">${cur0(v)}</text>`); }
  ms.forEach((m, j) => {
    const x = j * g + (g - bw) / 2; let y = H; const sel = noPer(m);
    out.push(`<rect x="${j * g}" y="0" width="${g}" height="${H}" fill="transparent" data-tip="${rc(m)}<br>Total: <b>R$ ${brl(tot[j])}</b>"/>`);
    ests.forEach((i) => { const l = D.linhas.find((o) => o.e === i && o.c === m); const v = l ? (+l[k] || 0) : 0; const h = v / mx * H;
      if (h > 0) out.push(`<rect x="${x}" y="${y - h + 1}" width="${bw}" height="${Math.max(h - 2, 0.5)}" rx="3" fill="${corE(i)}" opacity="${sel ? 1 : 0.28}" data-tip="${esc(D.estabs[i].rot)} · ${rc(m)}<br><b>R$ ${brl(v)}</b>"/>`); y -= h; });
    const falta = D.faltas.some((f) => f[1] === m && ests.includes(f[0]));
    if (falta) out.push(`<text x="${x + bw / 2}" y="${y - 6}" text-anchor="middle" font-size="12" fill="#b42318" font-weight="700" data-tip="Sem arquivo: ${esc(D.faltas.filter((f) => f[1] === m && ests.includes(f[0])).map((f) => D.estabs[f[0]].rot).join(', '))} · ${rc(m)}">⚠</text>`);
    if (n <= 14 || j % Math.ceil(n / 14) === 0) out.push(`<text x="${x + bw / 2}" y="${H + 16}" text-anchor="middle" font-size="11" fill="#7a83a6">${MES[+m.slice(5) - 1]}${n > 12 ? '/' + m.slice(2, 4) : ''}</text>`);
  });
  return `<svg viewBox="-62 -8 ${W + 66} ${H + 30}" width="100%" style="overflow:visible">${out.join('')}</svg>`;
}

function ligar() {
  document.querySelectorAll('#fEst button').forEach((b) => { b.onclick = () => { F.est = +b.dataset.e; tela(); }; });
  $('#fPer').onchange = (e) => { F.per = e.target.value; tela(); };
  const tip = $('#tip');
  document.querySelectorAll('[data-tip]').forEach((el) => {
    el.onmousemove = (ev) => { tip.innerHTML = el.getAttribute('data-tip'); tip.style.display = 'block'; tip.style.left = (ev.clientX + 14) + 'px'; tip.style.top = (ev.clientY + 12) + 'px'; };
    el.onmouseleave = () => { tip.style.display = 'none'; };
  });
}
if (D.estabs.length === 1) F.est = 0;
window.__filtroAtual = () => ({ est: F.est, per: F.per });
tela();
</script></body></html>'''
