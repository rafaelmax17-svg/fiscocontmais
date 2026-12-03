'use strict';
// Benefícios IBS/CBS por produto (Análise e Apuração · só com liberação do Admin): nas notas de VENDA da empresa, o
// enquadramento que a LC 214/2025 dá a cada produto pelo NCM × o que a nota destacou (CST, cClassTrib e redução).
// Núcleo: python/beneficios_saidas.py. Nenhum XML é alterado.
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const rs = (v) => 'R$ ' + Number(v || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const ncm = (n) => (String(n || '').length === 8 ? `${n.slice(0, 4)}.${n.slice(4, 6)}.${n.slice(6)}` : String(n || ''));
  const cnpjF = (c) => (String(c || '').length === 14 ? c.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5') : String(c || ''));
  const MES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'];
  const mesBr = (m) => (/^\d{4}-\d{2}$/.test(m) ? `${MES[+m.slice(5) - 1]}/${m.slice(0, 4)}` : m);
  const SIT = {
    nao_usou: { r: 'Não usou a redução', c: 'er' }, sem_direito: { r: 'Redução sem direito', c: 'dv' },
    conferir: { r: 'Conferir', c: 'in' }, sem_grupo: { r: 'Nota sem IBS/CBS', c: 'cz' },
    operacao: { r: 'Benefício da operação', c: 'op' }, correto: { r: 'Correto', c: 'ok' },
  };
  const COR_FX = { 'Tributação integral': '#1f2a5a', 'Alíquota zero': '#0a8a5f', 'Redução de 60%': '#7c3aed', 'A conferir': '#c2410c' };
  const POR_PAG = 100;
  const S = { origem: null, busy: false, res: null, erro: '', aviso: '', filtro: '', busca: '', pag: 0, pasta: '', drive: false, salvo: null };

  function css() {
    if (document.getElementById('bfCss')) return;
    const st = document.createElement('style');
    st.id = 'bfCss';
    st.textContent = `
.bf{padding:22px 26px;max-width:1280px;color:#1f2a5a}
.bf-hd{display:flex;align-items:center;gap:14px;margin-bottom:14px}.bf-hd img{width:58px;height:58px}
.bf-hd h2{margin:0;font-size:21px}.bf-hd .sub{font-size:12.5px;color:#7a83a6}
.bf-card{background:#fff;border-radius:14px;padding:14px 18px;box-shadow:0 6px 18px #1f2a5a0d;margin-bottom:12px;font-size:13px;line-height:1.55}
.bf-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.bf-bt{border:0;cursor:pointer;background:linear-gradient(135deg,#6d28d9,#8b5cf6);color:#fff;border-radius:10px;padding:10px 18px;font-weight:700;font-size:13px}
.bf-bt.sec{background:#1f2a5a}.bf-bt.lt{background:#eef2ff;color:#1f2a5a}.bf-bt:disabled{opacity:.5;cursor:default}
.bf-orig{flex:1;min-width:240px;font-size:12.5px;color:#5b6488;word-break:break-all}
.bf-emp{font-size:13px;color:#5b6488;margin:0 0 10px 2px}.bf-emp b{color:#1f2a5a}
.bf-k{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-bottom:12px}
.bf-kc{background:#fff;border-radius:16px;padding:14px 16px;box-shadow:0 8px 22px #1f2a5a10;cursor:pointer;border:2px solid transparent;transition:transform .15s,border-color .15s}
.bf-kc:hover{transform:translateY(-2px)}.bf-kc.on{border-color:#8b5cf6}
.bf-kc .n{font-size:27px;font-weight:800}.bf-kc .l{font-size:11.5px;color:#7a83a6}.bf-kc .v{font-size:11px;color:#8a92b2;margin-top:2px}
.bf-kc.g .n{color:#0a8a5f}.bf-kc.r .n{color:#b42318}.bf-kc.o .n{color:#c2410c}.bf-kc.b .n{color:#3d55c4}
.bf-row{display:grid;grid-template-columns:460px 1fr;gap:12px;margin-bottom:12px}
.bf-c{background:#fff;border-radius:16px;box-shadow:0 8px 22px #1f2a5a10;padding:16px 18px}
.bf-c h3{margin:0 0 10px;font-size:14px}
.bf-dn{display:flex;align-items:center;gap:18px}.bf-lg div{font-size:12.5px;margin:7px 0;display:flex;align-items:center;gap:8px;white-space:nowrap}
.bf-lg i{display:inline-block;width:11px;height:11px;border-radius:3px;flex:none}.bf-lg small{color:#8a92b2;margin-left:auto;padding-left:8px}
.bf-arc{transition:stroke-dasharray 1.1s cubic-bezier(.2,.8,.2,1)}.bf-na .bf-arc,.bf-na .bf-hb .t i{transition:none}
.bf-hb{margin:9px 0;font-size:12.5px}.bf-hb b{float:right}.bf-hb .t{height:9px;border-radius:6px;background:#eef1f8;overflow:hidden;margin-top:4px}
.bf-hb .t i{display:block;height:100%;width:0;border-radius:6px;transition:width 1s cubic-bezier(.2,.8,.2,1)}
.bf-nota{font-size:12px;color:#5b6488;background:#f6f8fc;border-radius:10px;padding:9px 12px;margin-top:12px;line-height:1.5}
.bf-tb{background:#fff;border-radius:16px;box-shadow:0 8px 22px #1f2a5a10;overflow:hidden;margin-bottom:12px}
.bf-tbh{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid #f0f2f7;flex-wrap:wrap}
.bf-tbh h3{margin:0;font-size:14px;margin-right:auto}
.bf-chip{border:1px solid #e3e7f2;background:#fff;border-radius:20px;padding:5px 11px;font-size:12px;cursor:pointer;color:#1f2a5a}
.bf-chip.on{background:#1f2a5a;color:#fff;border-color:#1f2a5a}
.bf-busca{border:1px solid #e3e7f2;border-radius:10px;padding:7px 11px;font-size:12.5px;width:230px}
.bf table{width:100%;border-collapse:collapse;font-size:12.5px}.bf th{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#8a92b2;padding:9px 10px;background:#f7f9fd}
.bf td{padding:9px 10px;border-top:1px solid #f0f2f7;vertical-align:top}.bf small{color:#8a92b2}
.bf td.v{text-align:right;white-space:nowrap}
.bf-tg{display:inline-block;border-radius:20px;padding:2px 9px;font-size:11px;font-weight:700;white-space:nowrap}
.bf-tg.ok{background:#e3f7ef;color:#0a7a54}.bf-tg.er{background:#fdecea;color:#b42318}.bf-tg.dv{background:#fff1e6;color:#c2410c}
.bf-tg.in{background:#eef2ff;color:#3d55c4}.bf-tg.cz{background:#f1f2f6;color:#4b5563}.bf-tg.op{background:#f3e8ff;color:#6d28d9}
.bf-tg.is{background:#fff7e6;color:#92400e;margin-top:4px}
.bf-why{font-size:12px;color:#5b6488;background:#f6f8fc;border-radius:8px;padding:6px 9px;margin-top:5px;line-height:1.45}
.bf-cod{font-family:Consolas,monospace;font-size:11.5px;color:#3d55c4}
.bf-pg{display:flex;gap:8px;align-items:center;justify-content:flex-end;padding:10px 16px;font-size:12px;color:#7a83a6}
.bf-er{padding:10px 16px;background:#fdecea;color:#b42318;font-size:12.5px;border-radius:10px;margin-bottom:12px}
.bf-av{padding:10px 16px;background:#fff7e6;color:#7a4a00;font-size:12px;border-radius:10px;margin-bottom:12px;line-height:1.5}
.bf-okm{padding:10px 16px;background:#e7f8f1;color:#0a6b4a;font-size:12.5px;border-radius:10px;margin-bottom:12px;line-height:1.5}
.bf-prog{font-size:12.5px;color:#6d28d9;margin:0 0 10px 2px}
.bf-acts{display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap;margin-bottom:12px}`;
    document.head.appendChild(st);
  }

  function donut(fx, nProd) {
    const tot = fx.reduce((a, x) => a + x.valor, 0) || 1;
    let acc = 0;
    const arcs = fx.map((x) => {
      const p = (x.valor / tot) * 100;
      const a = `<circle class="bf-arc" cx="21" cy="21" r="15.9" fill="none" stroke="${COR_FX[x.faixa] || '#3d8bea'}" stroke-width="6"
        stroke-dasharray="0 100" data-d="${Math.max(p - 0.6, 0.01).toFixed(2)} ${(100 - Math.max(p - 0.6, 0.01)).toFixed(2)}" stroke-dashoffset="${(25 - acc).toFixed(2)}"/>`;
      acc += p;
      return a;
    }).join('');
    const lg = fx.map((x) => `<div><i style="background:${COR_FX[x.faixa] || '#3d8bea'}"></i>${e(x.faixa)}<small>${Math.round((x.valor / tot) * 100)}% · ${x.produtos} prod.</small></div>`).join('');
    return `<div class="bf-dn"><svg width="140" height="140" style="flex:none" viewBox="0 0 42 42"><circle cx="21" cy="21" r="15.9" fill="none" stroke="#eef1f8" stroke-width="6"/>${arcs}
      <text x="21" y="21" text-anchor="middle" font-size="5" font-weight="800" fill="#1f2a5a">${nProd}</text><text x="21" y="25.2" text-anchor="middle" font-size="2.8" fill="#8a92b2">produtos</text></svg>
      <div class="bf-lg" style="flex:1">${lg}</div></div>`;
  }

  function barras(k) {
    const itens = [['nao_usou', '#b42318'], ['sem_direito', '#c2410c'], ['conferir', '#3d55c4'], ['sem_grupo', '#6b7280'], ['operacao', '#7c3aed'], ['correto', '#0a8a5f']];
    const mx = Math.max(1, ...itens.map(([s]) => k[s] || 0));
    return itens.map(([s, cor]) => `<div class="bf-hb">${SIT[s].r} <b>${k[s] || 0}</b><div class="t"><i style="background:${cor}" data-w="${((k[s] || 0) / mx) * 100}%"></i></div></div>`).join('');
  }

  function filtrados() {
    const r = S.res;
    if (!r) return [];
    const q = S.busca.trim().toUpperCase();
    return r.produtos.filter((p) => {
      if (S.filtro === 'beneficio' && !(p.enq.red > 0)) return false;
      if (S.filtro && S.filtro !== 'beneficio' && p.sit !== S.filtro) return false;
      if (q && !(`${p.desc} ${p.cod} ${p.ncm} ${ncm(p.ncm)}`.toUpperCase().includes(q))) return false;
      return true;
    });
  }

  function linhas(lista) {
    return lista.map((p) => {
      const s = SIT[p.sit];
      const q = p.enq;
      return `<tr>
        <td><b>${e(p.desc)}</b><br><small>Cód. ${e(p.cod)} · NCM ${ncm(p.ncm)}</small>${p.is ? `<br><span class="bf-tg is">Imposto Seletivo em 2027 · ${e(p.is)}</span>` : ''}</td>
        <td><b>${e(q.faixa)}</b><br><small>${e(q.nome)}</small><br><small>${e(q.lei)}</small>${q.cond ? `<br><small>Condição: ${e(q.cond)}</small>` : ''}</td>
        <td><span class="bf-cod">CST ${e(q.cst)} · ${e(q.cclass)}</span></td>
        <td>${e(p.na_nota)}<br><small class="bf-cod">${e(p.na_nota_cod)}</small></td>
        <td class="v">${rs(p.valor)}<br><small>${p.notas} nota(s)</small></td>
        <td><span class="bf-tg ${s.c}">${s.r}</span>${p.texto ? `<div class="bf-why">${e(p.texto)}</div>` : ''}${p.ex && p.sit !== 'correto' ? `<small>Ex.: ${p.ex.mod === '65' ? 'NFC-e' : 'NF-e'} ${e(p.ex.num)}, item ${e(p.ex.item)}</small>` : ''}</td>
      </tr>`;
    }).join('');
  }

  function desenha() {
    const raiz = document.getElementById('bfRaiz');
    if (!raiz) return;
    const r = S.res;
    const semAnim = !!(S._animou && r);
    const orig = S.origem ? (S.origem.pasta ? `Pasta: <b>${e(S.origem.pasta)}</b> (com subpastas e .zip)` : `<b>${S.origem.arquivos.length}</b> arquivo(s) escolhido(s)`) : 'Escolha os XMLs das notas de venda (NF-e e NFC-e) da empresa — pasta, .zip ou arquivos.';
    let corpo = '';
    if (r) {
      const k = r.kpi;
      const lista = filtrados();
      const pags = Math.max(1, Math.ceil(lista.length / POR_PAG));
      if (S.pag >= pags) S.pag = pags - 1;
      const pagina = lista.slice(S.pag * POR_PAG, (S.pag + 1) * POR_PAG);
      const ign = Object.entries(r.ignorados || {}).map(([t, q]) => `${q} ${t}`).join(' · ');
      const kc = (f, cls, n, l, v) => `<div class="bf-kc ${cls} ${S.filtro === f ? 'on' : ''}" data-f="${f}"><div class="n" data-n="${n}">0</div><div class="l">${l}</div>${v ? `<div class="v">${v}</div>` : ''}</div>`;
      const chips = [['', 'Todos'], ['nao_usou', 'Não usou'], ['sem_direito', 'Sem direito'], ['conferir', 'Conferir'], ['sem_grupo', 'Sem IBS/CBS'], ['operacao', 'Da operação'], ['correto', 'Corretos']]
        .map(([f, t]) => `<button class="bf-chip ${S.filtro === f ? 'on' : ''}" data-f="${f}">${t}</button>`).join('');
      corpo = `
      <div class="bf-emp"><b>${e(r.empresa || 'Empresa')}</b> · CNPJ ${cnpjF(r.cnpj)}${r.regime ? ` · ${e(r.regime)}` : ''} · ${r.notas} notas de venda de ${e(r.meses.map(mesBr).join(', '))} · ${rs(r.vendido)} vendidos</div>
      ${ign ? `<div class="bf-av">Fora da análise: ${e(ign)}.</div>` : ''}
      <div class="bf-k">
        ${kc('', '', k.produtos, 'produtos vendidos')}
        ${kc('beneficio', 'g', k.com_beneficio, 'têm redução ou alíquota zero')}
        ${kc('nao_usou', 'r', k.nao_usou, 'com redução que a nota não usou', k.valor_nao_usou ? rs(k.valor_nao_usou) + ' vendidos' : '')}
        ${kc('sem_direito', 'o', k.sem_direito, 'usaram redução sem ter direito', k.valor_sem_direito ? rs(k.valor_sem_direito) + ' vendidos' : '')}
        ${kc('conferir', 'b', k.conferir, 'dependem de confirmação')}
      </div>
      <div class="bf-row">
        <div class="bf-c"><h3>Vendas por enquadramento da LC 214</h3>${donut(r.por_faixa, k.produtos)}
          <div class="bf-nota">Enquadramento pelo NCM (e pela descrição em poucos casos): arts. 125, 133, 135, 136, 138, 147 e 148 da LC 214/2025
          (Anexos I, VII, VIII, IX e XV) e tabela cClassTrib ${e(r.tabela.versao)}.</div></div>
        <div class="bf-c"><h3>Produtos por situação</h3>${barras(k)}
          <div class="bf-nota">2026 é o ano de teste do IBS e da CBS (CBS 0,9% e IBS 0,1%; sem recolhimento para quem cumpre as obrigações acessórias — LC 214/2025, art. 348, § 1º). Diferença destacada nas notas do período:
          ${rs(k.dif_a_mais)} a mais (redução não usada) e ${rs(k.dif_a_menos)} a menos (redução sem direito). O que importa agora é o
          cadastro do produto no emissor: a cobrança da CBS começa em 2027.${k.sem_grupo ? ` ${k.sem_grupo} produto(s) saíram em nota sem o grupo IBS/CBS${r.regime && /Simples|MEI/.test(r.regime) ? ' — no Simples Nacional o grupo ainda não é exigido; a lista serve para deixar o cadastro pronto' : ''}.` : ''}</div></div>
      </div>
      ${S.salvo ? `<div class="bf-okm">Salvo na pasta da empresa: <b>${e(S.salvo.dir)}</b> — ${S.salvo.arquivos.map(e).join(' e ')}. <button class="bf-bt sec" id="bfAbrir" style="margin-left:8px;padding:6px 12px">Abrir pasta</button></div>` : ''}
      <div class="bf-acts">
        <button class="bf-bt lt" id="bfXlsx">Exportar Excel</button>
        <button class="bf-bt sec" id="bfOri">Orientação para o cliente</button>
        <button class="bf-bt" id="bfPasta">Salvar na pasta da empresa</button>
      </div>
      <div class="bf-tb">
        <div class="bf-tbh"><h3>Produtos (${lista.length})</h3>${chips}<input class="bf-busca" id="bfBusca" placeholder="Buscar produto, código ou NCM" value="${e(S.busca)}"></div>
        <div style="overflow:auto"><table><tr><th>Produto / NCM</th><th>Enquadramento correto</th><th>Cadastro correto</th><th>Na nota</th><th style="text-align:right">Vendido</th><th>Situação</th></tr>
        ${linhas(pagina) || '<tr><td colspan="6" style="text-align:center;color:#8a92b2;padding:22px">Nenhum produto neste filtro.</td></tr>'}</table></div>
        ${pags > 1 ? `<div class="bf-pg"><button class="bf-chip" id="bfAnt" ${S.pag ? '' : 'disabled'}>‹ Anterior</button>Página ${S.pag + 1} de ${pags}<button class="bf-chip" id="bfProx" ${S.pag < pags - 1 ? '' : 'disabled'}>Próxima ›</button></div>` : ''}
      </div>`;
    }
    raiz.innerHTML = `<div class="bf ${semAnim ? 'bf-na' : ''}">
      <div class="bf-hd"><img src="img/menu/m-fiscal-benef.png" alt=""><div><h2>Benefícios de IBS/CBS por produto</h2>
        <div class="sub">Nas notas de venda: o enquadramento de cada produto na LC 214/2025 × o que a nota destacou (CST, cClassTrib e redução).</div></div></div>
      <div class="bf-card bf-bar">
        <button class="bf-bt lt" id="bfDir" ${S.busy ? 'disabled' : ''}>Escolher pasta</button>
        <button class="bf-bt lt" id="bfArqs" ${S.busy ? 'disabled' : ''}>Escolher arquivos</button>
        <div class="bf-orig">${orig}</div>
        <button class="bf-bt" id="bfIr" ${S.busy || !S.origem ? 'disabled' : ''}>Analisar produtos</button>
      </div>
      ${S.busy ? '<div class="bf-prog">Lendo as notas e conferindo os produtos…</div>' : ''}
      ${S.erro ? `<div class="bf-er">${e(S.erro)}</div>` : ''}
      ${S.aviso ? `<div class="bf-av">${e(S.aviso)}</div>` : ''}
      ${corpo}
    </div>`;
    liga();
    anima(semAnim);
    S._animou = !!r;
  }

  function anima(sem) {
    requestAnimationFrame(() => {
      document.querySelectorAll('#bfRaiz .bf-arc').forEach((c) => { c.setAttribute('stroke-dasharray', c.dataset.d); });
      document.querySelectorAll('#bfRaiz .bf-hb .t i').forEach((i) => { i.style.width = i.dataset.w; });
      document.querySelectorAll('#bfRaiz .bf-kc .n').forEach((el) => {
        const alvo = +el.dataset.n || 0;
        if (sem) { el.textContent = alvo.toLocaleString('pt-BR'); return; }
        const t0 = performance.now();
        const passo = (t) => {
          const f = Math.min(1, (t - t0) / 900);
          el.textContent = Math.round(alvo * (1 - Math.pow(1 - f, 3))).toLocaleString('pt-BR');
          if (f < 1) requestAnimationFrame(passo);
        };
        requestAnimationFrame(passo);
      });
    });
  }

  // redesenha só a tabela (filtro/busca/página) sem tocar a animação de novo
  function redesenhaTabela() {
    const foco = document.activeElement && document.activeElement.id === 'bfBusca';
    const pos = foco ? document.activeElement.selectionStart : 0;
    desenha();
    if (foco) { const b = document.getElementById('bfBusca'); b.focus(); b.setSelectionRange(pos, pos); }
  }

  function liga() {
    const on = (id, fn) => { const b = document.getElementById(id); if (b) b.addEventListener('click', fn); };
    on('bfDir', () => escolher('pasta'));
    on('bfArqs', () => escolher('arquivos'));
    on('bfIr', analisar);
    on('bfXlsx', () => exportar('xlsx'));
    on('bfOri', () => exportar('html'));
    on('bfPasta', salvarPasta);
    on('bfAbrir', async () => { const x = await window.fiscocont.benef.abrirPasta(); if (x && x.error) { S.erro = x.error; desenha(); } });
    on('bfAnt', () => { S.pag = Math.max(0, S.pag - 1); redesenhaTabela(); });
    on('bfProx', () => { S.pag += 1; redesenhaTabela(); });
    document.querySelectorAll('#bfRaiz [data-f]').forEach((b) => b.addEventListener('click', () => {
      const f = b.dataset.f;
      S.filtro = S.filtro === f && b.classList.contains('bf-kc') ? '' : f;
      S.pag = 0;
      redesenhaTabela();
    }));
    const bu = document.getElementById('bfBusca');
    if (bu) {
      let t = null;
      bu.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => { S.busca = bu.value; S.pag = 0; redesenhaTabela(); }, 250); });
    }
  }

  async function escolher(modo) {
    const r = await window.fiscocont.benef.escolher(modo);
    if (!r || r.error) { S.erro = (r && r.error) || 'Não consegui abrir a escolha.'; desenha(); return; }
    if (r.cancelado) return;
    S.origem = r.pasta ? { pasta: r.pasta } : { arquivos: r.arquivos };
    S.res = null; S.erro = ''; S.aviso = ''; S.salvo = null; S._animou = false;
    desenha();
  }

  async function analisar() {
    if (!S.origem || S.busy) return;
    S.busy = true; S.erro = ''; S.aviso = ''; S.res = null; S.salvo = null; S.filtro = ''; S.busca = ''; S.pag = 0; S._animou = false;
    desenha();
    try {
      const r = await window.fiscocont.benef.analisar(S.origem);
      if (!r || r.error) S.erro = (r && r.error) || 'Falha na análise.';
      else { S.res = r.res; S.pasta = r.pastaCliente || ''; S.drive = !!r.drive; }
    } catch (err) { S.erro = String(err.message || err); }
    S.busy = false;
    desenha();
  }

  async function exportar(formato) {
    const r = await window.fiscocont.benef.exportar(formato);
    if (!r || r.cancelado) return;
    if (r.error) { S.erro = r.error; S._animou = true; desenha(); }
  }

  async function salvarPasta() {
    S.erro = ''; S.aviso = '';
    let r = await window.fiscocont.benef.salvarPasta();
    if (r && r.semPasta) {
      S.aviso = `Não achei a pasta de "${S.res.empresa}" no drive. Escolha a pasta da empresa (Fiscal - <regime>\\<empresa>).`;
      desenha();
      r = await window.fiscocont.benef.escolherPasta();
      if (!r || r.cancelado) return;
    }
    if (!r || r.error) { S.erro = (r && r.error) || 'Não consegui salvar.'; S._animou = true; desenha(); return; }
    S.salvo = { dir: r.dir, arquivos: r.arquivos }; S.aviso = ''; S._animou = true;
    desenha();
  }

  window._bfEntrar = () => { css(); S._animou = false; desenha(); };
}());
