'use strict';
// Análise de Itens (toda a equipe do Fiscal): SPED Fiscal do cliente × SPED Fiscal do Domínio do mesmo mês.
// Entradas item a item (produto, descrição, NCM, unidade, CFOP, CST, ICMS) e saídas nota a nota (valor, base, ICMS, C190).
// Tela "opção 1" escolhida pelo Rafael (28/11/2026): cartões de resumo + abas por divergência + aba de-para.
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const rs = (v) => Number(v || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const qt = (v) => Number(v || 0).toLocaleString('pt-BR', { maximumFractionDigits: 4 });
  const ncmF = (n) => (n && n.length === 8 ? `${n.slice(0, 4)}.${n.slice(4, 6)}.${n.slice(6)}` : n || '—');
  const S = { cli: null, dom: null, res: null, busy: false, lado: 'ent', aba: '', gerando: false, gerado: null };

  function css() {
    if (document.getElementById('itCss')) return;
    const st = document.createElement('style');
    st.id = 'itCss';
    st.textContent = `
.it{padding:22px 26px;max-width:1240px;color:#1f2a5a}
.it h2{margin:0 0 2px;font-size:21px}.it .sub{font-size:12.5px;color:#7a83a6;margin-bottom:14px}
.it-top{display:flex;gap:10px;margin-bottom:14px}
.it-f{flex:1;background:#fff;border:1px dashed #c9d0e4;border-radius:12px;padding:10px 14px;font-size:12.5px;color:#5b6488;cursor:pointer;text-align:left}
.it-f:hover{border-color:#e8611c}.it-f b{display:block;color:#1f2a5a;font-size:13px}.it-f.ok{border-style:solid;border-color:#9fd8c2;background:#f5fcf9}
.it-bt{border:0;cursor:pointer;background:linear-gradient(135deg,#e8611c,#ff9a56);color:#fff;border-radius:11px;padding:0 22px;font-weight:700;font-size:13.5px}
.it-bt:disabled{opacity:.5;cursor:default}
.it-hd{display:flex;justify-content:space-between;align-items:center;background:linear-gradient(120deg,#1a2350,#2b3a72);color:#fff;border-radius:16px;padding:14px 20px;margin-bottom:12px}
.it-hd b{font-size:16px}.it-hd small{color:#c7cff0;font-size:12px}
.it-seg{display:flex;gap:6px;margin-bottom:12px}.it-seg button{border:1px solid #d6dbe8;background:#fff;border-radius:10px;padding:8px 16px;font-weight:700;font-size:13px;color:#5b6488;cursor:pointer}
.it-seg button.on{background:#1f2a5a;color:#fff;border-color:#1f2a5a}
.it-k{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:12px}
.it-kc{background:#fff;border-radius:14px;padding:12px 14px;box-shadow:0 6px 18px #1f2a5a0d;cursor:pointer;border:2px solid transparent}
.it-kc.on{border-color:#e8611c}.it-kc .n{font-size:22px;font-weight:800}.it-kc .l{font-size:11.5px;color:#7a83a6}.it-kc.r .n{color:#c2410c}.it-kc.g .n{color:#0a8a5f}
.it-c{background:#fff;border-radius:16px;box-shadow:0 8px 22px #1f2a5a0d;overflow:hidden}
.it-tabs{display:flex;gap:4px;padding:10px 12px 0;border-bottom:1px solid #eef0f6;flex-wrap:wrap}
.it-tabs button{border:0;background:none;padding:8px 12px;font-size:12.5px;font-weight:700;color:#7a83a6;border-radius:9px 9px 0 0;cursor:pointer}
.it-tabs button.on{color:#1f2a5a;background:#fff6ef;box-shadow:inset 0 -2px 0 #e8611c}
.it table{width:100%;border-collapse:collapse;font-size:12px}.it th{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#8a92b2;padding:9px 10px;background:#f7f9fd;position:sticky;top:0}
.it td{padding:9px 10px;border-top:1px solid #f0f2f7;vertical-align:top}.it td.r{text-align:right;white-space:nowrap}
.it-t{display:inline-block;font-size:10.5px;font-weight:700;border-radius:6px;padding:2px 7px;margin:0 4px 3px 0}
.it-t.r{background:#fdecea;color:#b42318}.it-t.w{background:#fff4e5;color:#b45309}.it-t.g{background:#e7f8f1;color:#0a8a5f}.it-t.b{background:#e9edfb;color:#3d55c4}
.it .cli{color:#3d55c4}.it .dom{color:#9a4a00}.it small{color:#8a92b2}.it .ob{color:#9a4a00;font-weight:600;font-size:11.5px;margin-top:4px}
.it-vz{padding:28px;text-align:center;color:#8a92b2;font-size:13px}.it-scroll{max-height:560px;overflow:auto}
.it-foot{font-size:11px;color:#8a92b2;margin-top:10px;line-height:1.5}
.it-gera{display:flex;justify-content:space-between;gap:14px;align-items:center;padding:14px 16px;background:#fff8f2;border-bottom:1px solid #f6dcc7}
.it-gera b{display:block;font-size:13px}.it-gera .it-bt{padding:11px 18px;white-space:nowrap}
.it-ok{padding:10px 16px;background:#e7f8f1;color:#0a6b4a;font-size:12.5px}.it-cf{padding:10px 16px;background:#fdecea;color:#b42318;font-size:12.5px}`;
    document.head.appendChild(st);
  }

  const nota = (n) => `${n.mod === '65' ? 'NFC-e' : n.mod === '55' ? 'NF-e' : 'Mod. ' + e(n.mod)} ${e(Number(n.num).toLocaleString('pt-BR'))}<br><small>${e(n.data)}${n.part ? ' · ' + e(n.part) : ''}</small>`;
  const prod = (p, cls) => `<b class="${cls}">${e(p.cod)}</b> · ${e(p.descr || '(sem cadastro)')}<br><small>NCM ${ncmF(p.ncm)}${p.tipo_nome ? ' · ' + e(p.tipo_nome) : ''}</small>`;

  // agrupa por par de produtos (cliente → Domínio) as divergências de cadastro, com as notas onde aparecem
  function porProduto(lista) {
    const m = new Map();
    lista.forEach((x) => {
      const k = x.cli.cod + '|' + x.dom.cod;
      if (!m.has(k)) m.set(k, { ...x, notas: [] });
      m.get(k).notas.push(x.nota.num);
    });
    return [...m.values()];
  }
  function tabProdutos(lista, extra) {
    if (!lista.length) return '<div class="it-vz">Nenhuma diferença.</div>';
    return `<table><tr><th>Cliente</th><th>Domínio</th><th>Notas</th><th></th></tr>${porProduto(lista).map((x) => `<tr>
      <td>${prod(x.cli, 'cli')}</td><td>${prod(x.dom, 'dom')}</td>
      <td>${x.notas.length}<br><small>${x.notas.slice(0, 8).map(e).join(', ')}${x.notas.length > 8 ? '…' : ''}</small></td>
      <td>${extra(x)}</td></tr>`).join('')}</table>`;
  }
  function tabUnidade(lista) {
    if (!lista.length) return '<div class="it-vz">Nenhuma diferença.</div>';
    return `<table><tr><th>Nota · item</th><th>Produto (cliente)</th><th class="r">Cliente</th><th class="r">Domínio</th></tr>${lista.map((x) => `<tr>
      <td>${nota(x.nota)} · item ${e(x.cli.n)}</td><td>${prod(x.cli, 'cli')}</td>
      <td class="r cli">${qt(x.cli.qtd)} ${e(x.cli.unid)}</td><td class="r dom">${qt(x.dom.qtd)} ${e(x.dom.unid)}</td></tr>`).join('')}</table>`;
  }
  function tabTrib(lista) {
    if (!lista.length) return '<div class="it-vz">Nenhuma diferença.</div>';
    const lado = (x) => `CFOP ${e(x.cfop)} · CST ${e(x.cst)}<br><small>base ${rs(x.bc)} · ${qt(x.aliq)}% · ICMS ${rs(x.icms)}${x.icms_st ? ` · ST ${rs(x.icms_st)}` : ''}</small>`;
    return `<table><tr><th>Nota · item</th><th>Produto</th><th>Cliente</th><th>Domínio</th><th>Diferença</th></tr>${lista.map((x) => `<tr>
      <td>${nota(x.nota)} · item ${e(x.cli.n)}</td><td>${e(x.cli.descr)}<br><small>R$ ${rs(x.cli.valor)} · ${e(x.cli.tipo_nome)}</small></td>
      <td class="cli">${lado(x.cli)}</td><td class="dom">${lado(x.dom)}</td>
      <td>${x.campos.map((c) => `<span class="it-t w">${e(c)}</span>`).join('')}${(x.notas || []).map((o) => `<div class="ob">${e(o)}</div>`).join('')}</td></tr>`).join('')}</table>`;
  }
  function tabFaltam(a, b) {
    const linha = (x, onde) => `<tr><td>${nota(x)}</td><td class="r">R$ ${rs(x.valor)}</td><td><span class="it-t r">${onde}</span>${x.obs ? `<div class="ob">${e(x.obs)}</div>` : ''}</td>
      <td>${(x.produtos || []).map((p) => `${e(p.cod)} · ${e(p.descr)} <small>CFOP ${e(p.cfop)}${p.icms ? ` · ICMS ${rs(p.icms)}` : ''}</small>`).join('<br>') || '<small>—</small>'}</td></tr>`;
    if (!a.length && !b.length) return '<div class="it-vz">As notas estão nos dois arquivos.</div>';
    return `<table><tr><th>Nota</th><th class="r">Valor</th><th>Onde está</th><th>Itens</th></tr>${a.map((x) => linha(x, 'só no SPED do cliente')).join('')}${b.map((x) => linha(x, 'só no SPED do Domínio')).join('')}</table>`;
  }
  function tabRepetidas(lista) {
    if (!lista.length) return '<div class="it-vz">Nenhuma nota repetida.</div>';
    return `<table><tr><th>Nota</th><th>Arquivo</th><th>Como aparece</th></tr>${lista.map((x) => `<tr><td>${nota(x.nota)}<br><small>${e(x.nota.chave)}</small></td>
      <td><span class="it-t r">${e(x.arquivo)} · ${x.vezes}×</span><div class="ob">${e(x.motivo)}</div></td><td>${x.como.map(e).join('<br>')}</td></tr>`).join('')}</table>`;
  }
  function tabDepara(lista) {
    return `<table><tr><th>Cliente</th><th>Domínio</th><th>Notas</th><th>Situação</th></tr>${lista.map((x) => `<tr>
      <td>${prod(x.cli, 'cli')}</td><td>${prod(x.dom, 'dom')}</td><td>${x.notas}</td>
      <td>${x.status.length ? x.status.map((s) => `<span class="it-t ${s === 'produto trocado' || s.startsWith('vários') || s.startsWith('cliente em') ? 'r' : 'w'}">${e(s)}</span>`).join('') : '<span class="it-t g">ok</span>'}</td></tr>`).join('')}</table>`;
  }
  function tabCorrecao(c) {
    const lista = (c && c.produtos) || [];
    const conf = (c && c.conflitos) || [];
    if (!lista.length && !conf.length) return '<div class="it-vz">O código e a descrição dos itens de entrada do Domínio já estão iguais aos do cliente.</div>';
    const acao = { 'código trocado': ['b', 'código e descrição trocados no 0200'], 'novo cadastro': ['b', 'código do cliente cadastrado no 0200'], 'descrição': ['w', 'descrição corrigida no 0200'] };
    const g = S.gerado;
    return `<div class="it-gera"><div><b>O SPED do Domínio passa a usar o código e a descrição do cliente nos itens de entrada.</b>
        <small>Mudam o código e a descrição (C170 e 0200); no produto trocado, também o NCM do cliente — unidade e o resto ficam como estão · ${c.itens} itens de nota · ${lista.length} produtos · gera um arquivo NOVO, o do Domínio não muda</small></div>
        <button class="it-bt" id="itCorr" ${S.gerando ? 'disabled' : ''}>${S.gerando ? 'Gerando…' : 'Gerar SPED do Domínio corrigido'}</button></div>
      ${g ? `<div class="it-ok">✔ Arquivo gerado: <b>${e(g.arquivo)}</b> (${(g.tamanho / 1024).toLocaleString('pt-BR', { maximumFractionDigits: 0 })} KB) · ${g.res.itens} itens com o código do cliente${g.res.cadastros_removidos && g.res.cadastros_removidos.length ? ` · ${g.res.cadastros_removidos.length} cadastros sem uso saíram do 0200` : ''}.</div>` : ''}
      ${conf.length ? `<div class="it-cf">${conf.map((x) => `⚠ Código ${e(x.codigo)} não foi alterado: ${e(x.motivo)}${x.notas ? ` (notas ${x.notas.map(e).join(', ')})` : ''}.`).join('<br>')}</div>` : ''}
      <table><tr><th>No Domínio hoje</th><th>Fica como no cliente</th><th>Itens · notas</th><th>O que muda</th></tr>${lista.map((x) => `<tr>
      <td>${x.de.map((d) => `<b class="dom">${e(d.cod)}</b> · ${e(d.descr)}<br><small>NCM ${ncmF(d.ncm)}</small>`).join('<br>')}</td>
      <td><b class="cli">${e(x.para.cod)}</b> · ${e(x.para.descr)}<br><small>NCM ${ncmF(x.para.ncm)}</small></td>
      <td>${x.itens}<br><small>${x.notas.slice(0, 8).map(e).join(', ')}${x.notas.length > 8 ? '…' : ''}</small></td>
      <td>${x.trocado ? '<span class="it-t r">produto trocado</span>' : ''}${x.itens ? '<span class="it-t b">código do item na nota</span>' : ''}<span class="it-t ${(acao[x.acao] || ['b'])[0]}">${e((acao[x.acao] || ['', x.acao])[1])}</span>${x.ncm_muda ? `<span class="it-t r">NCM ${ncmF(x.de[0].ncm)} → ${ncmF(x.para.ncm)}</span>` : ''}</td></tr>`).join('')}</table>`;
  }

  function tabSaidas(lista) {
    if (!lista.length) return '<div class="it-vz">As saídas batem nota a nota.</div>';
    const g = (v) => `${rs(v[0])} · base ${rs(v[1])} · ICMS ${rs(v[2])}`;
    return `<table><tr><th>Nota</th><th>Cliente</th><th>Domínio</th><th>Diferença</th></tr>${lista.map((x) => `<tr><td>${nota(x.nota)}</td>
      <td class="cli">R$ ${rs(x.cli.valor)}<br><small>base ${rs(x.cli.bc)} · ICMS ${rs(x.cli.icms)} · ${e(x.sit[0])}</small></td>
      <td class="dom">R$ ${rs(x.dom.valor)}<br><small>base ${rs(x.dom.bc)} · ICMS ${rs(x.dom.icms)} · ${e(x.sit[1])}</small></td>
      <td>${x.campos.map((c) => `<span class="it-t w">${e(c)}</span>`).join('')}
        ${x.grupos.map((k) => `<div><small>CST ${e(k.cst)} · CFOP ${e(k.cfop)} · ${qt(k.aliq)}%:</small> <span class="cli">${g(k.cli)}</span> × <span class="dom">${g(k.dom)}</span></div>`).join('')}
        ${x.notas.map((o) => `<div class="ob">${e(o)}</div>`).join('')}</td></tr>`).join('')}</table>`;
  }
  function tabTotais(lista) {
    const c = (v) => `${rs(v[0])}<br><small>base ${rs(v[1])} · ICMS ${rs(v[2])}</small>`;
    return `<table><tr><th>CFOP · CST</th><th class="r">Cliente</th><th class="r">Domínio</th><th class="r">Diferença (Domínio − cliente)</th></tr>${lista.map((t) => `<tr>
      <td><b>${e(t.cfop)}</b> · CST ${e(t.cst)}</td><td class="r cli">${c(t.cli)}</td><td class="r dom">${c(t.dom)}</td>
      <td class="r">${t.dif ? [[0, 'valor'], [1, 'base'], [2, 'ICMS']].filter(([i]) => Math.abs(t.dom[i] - t.cli[i]) > 0.009)
        .map(([i, n]) => `<span class="it-t r">${n} ${rs(t.dom[i] - t.cli[i])}</span>`).join('<br>') : '<span class="it-t g">igual</span>'}</td></tr>`).join('')}</table>`;
  }

  function abas() {
    const r = S.res, E = r.entradas, Sd = r.saidas, rp = r.repetidas || [];
    const nProd = (l) => porProduto(l).length;
    if (S.lado === 'ent') {
      return [
        ['corr', 'Correção do Domínio', (r.correcao && r.correcao.produtos.length) || 0, () => tabCorrecao(r.correcao)],
        ['trocado', 'Produto trocado', nProd(E.trocado), () => tabProdutos(E.trocado, (x) => `<span class="it-t r">produto trocado</span>${x.cli.ncm !== x.dom.ncm ? '<span class="it-t r">NCM</span>' : ''}`)],
        ['descricao', 'Descrição', nProd(E.descricao), () => tabProdutos(E.descricao, (x) => `<span class="it-t w">${e(x.motivo)}</span>`)],
        ['ncm', 'NCM', nProd(E.ncm), () => tabProdutos(E.ncm, () => '<span class="it-t r">NCM diferente</span>')],
        ['unidade', 'Unidade e quantidade', E.unidade.length, () => tabUnidade(E.unidade)],
        ['trib', 'CFOP · CST · ICMS', E.tributacao.length, () => tabTrib(E.tributacao)],
        ['faltam', 'Notas faltando', E.faltam_dominio.length + E.faltam_cliente.length, () => tabFaltam(E.faltam_dominio, E.faltam_cliente)],
        ['rep', 'Notas repetidas', rp.length, () => tabRepetidas(rp)],
        ['depara', 'De-para de produtos', E.depara.length, () => tabDepara(E.depara)],
      ];
    }
    return [
      ['sdif', 'Notas com diferença', Sd.notas.length, () => tabSaidas(Sd.notas)],
      ['sfalt', 'Notas faltando', Sd.faltam_dominio.length + Sd.faltam_cliente.length, () => tabFaltam(Sd.faltam_dominio, Sd.faltam_cliente)],
      ['rep', 'Notas repetidas', rp.length, () => tabRepetidas(rp)],
      ['stot', 'Totais por CFOP e CST', Sd.totais.filter((t) => t.dif).length, () => tabTotais(Sd.totais)],
    ];
  }

  function cartoes() {
    const r = S.res.resumo, E = S.res.entradas;
    const k = (aba, n, l, ok) => `<div class="it-kc ${n ? 'r' : 'g'} ${S.aba === aba ? 'on' : ''}" data-aba="${aba}"><div class="n">${Number(n).toLocaleString('pt-BR')}</div><div class="l">${l}</div></div>`;
    if (S.lado === 'ent') {
      return `<div class="it-k">
        <div class="it-kc"><div class="n">${r.itens_entrada.toLocaleString('pt-BR')}</div><div class="l">itens ligados em ${r.notas_entrada} notas</div></div>
        ${k('corr', (S.res.correcao && S.res.correcao.produtos.length) || 0, 'produtos a corrigir no Domínio')}${k(porProduto(E.ncm).length ? 'ncm' : 'descricao', porProduto(E.ncm).length + porProduto(E.descricao).length, 'descrição ou NCM diferente')}
        ${k('trib', r.tributacao, 'itens com CFOP, CST ou ICMS diferente')}${k('faltam', r.faltam_entrada + r.repetidas, 'notas faltando ou repetidas')}</div>`;
    }
    return `<div class="it-k">
      <div class="it-kc"><div class="n">${r.notas_saida.toLocaleString('pt-BR')}</div><div class="l">notas de saída ligadas</div></div>
      ${k('sdif', r.saidas_dif, 'notas com valor, base ou ICMS diferente')}${k('sfalt', r.faltam_saida, 'notas faltando')}
      ${k('rep', r.repetidas, 'notas repetidas')}${k('stot', r.totais_dif, 'CFOP × CST com total diferente')}</div>`;
  }

  function desenha() {
    const raiz = document.getElementById('itensRaiz');
    if (!raiz) return;
    css();
    let corpo = '';
    if (S.busy) corpo = '<div class="it-c"><div class="it-vz">Analisando os dois arquivos…</div></div>';
    else if (S.res && S.res.erro) corpo = `<div class="it-c"><div class="it-vz">${e(S.res.erro)}</div></div>`;
    else if (S.res) {
      const r = S.res, lista = abas();
      if (!lista.find((a) => a[0] === S.aba)) S.aba = (lista.find((a) => a[2]) || lista[0])[0];
      const atual = lista.find((a) => a[0] === S.aba);
      corpo = `<div class="it-hd"><div><b>${e(r.cliente.nome)}</b><br><small>CNPJ ${e(r.cliente.cnpj)} · ${e(r.cliente.ini.replace(/(\d\d)(\d\d)(\d{4})/, '$1/$2/$3'))} a ${e(r.cliente.fim.replace(/(\d\d)(\d\d)(\d{4})/, '$1/$2/$3'))}</small></div>
        <small>${r.resumo.docs_cli.toLocaleString('pt-BR')} notas e ${r.resumo.p0200_cli} produtos no cliente · ${r.resumo.docs_dom.toLocaleString('pt-BR')} notas e ${r.resumo.p0200_dom} produtos no Domínio</small></div>
        <div class="it-seg"><button data-lado="ent" class="${S.lado === 'ent' ? 'on' : ''}">Entradas · item a item</button><button data-lado="sai" class="${S.lado === 'sai' ? 'on' : ''}">Saídas · nota a nota</button></div>
        ${cartoes()}
        <div class="it-c"><div class="it-tabs">${lista.map((a) => `<button data-aba="${a[0]}" class="${a[0] === S.aba ? 'on' : ''}">${e(a[1])} (${a[2]})</button>`).join('')}</div>
        <div class="it-scroll">${atual[3]()}</div></div>
        <div class="it-foot">${S.lado === 'ent'
          ? 'Notas ligadas pela chave de acesso e itens pelo número do item (C170). Crédito de ICMS em uso e consumo: LC 87/1996, art. 33, I (só a partir de 01/01/2033).'
          : 'As notas emitidas pela empresa não têm itens no SPED (C170 dispensado pelo Guia Prático): a comparação das saídas é pelo total da nota e pelo analítico C190 (CST × CFOP × alíquota).'}
          Os arquivos não são alterados.</div>`;
    } else corpo = '<div class="it-c"><div class="it-vz">Escolha o SPED do cliente e o SPED gerado pelo Domínio do mesmo mês e clique em Analisar.</div></div>';
    raiz.innerHTML = `<div class="it"><h2>Análise de Itens</h2><div class="sub">SPED do cliente × SPED Fiscal do Domínio · entradas item a item e saídas nota a nota</div>
      <div class="it-top">
        <button class="it-f ${S.cli ? 'ok' : ''}" data-esc="cliente"><b>SPED do cliente</b>${S.cli ? e(S.cli.nome) : 'clique para escolher o arquivo'}</button>
        <button class="it-f ${S.dom ? 'ok' : ''}" data-esc="dominio"><b>SPED do Domínio</b>${S.dom ? e(S.dom.nome) : 'clique para escolher o arquivo'}</button>
        <button class="it-bt" id="itGo" ${S.cli && S.dom && !S.busy ? '' : 'disabled'}>Analisar</button></div>${corpo}</div>`;
    raiz.querySelectorAll('[data-esc]').forEach((b) => b.addEventListener('click', () => escolher(b.dataset.esc)));
    const go = document.getElementById('itGo');
    if (go) go.addEventListener('click', analisar);
    raiz.querySelectorAll('[data-lado]').forEach((b) => b.addEventListener('click', () => { S.lado = b.dataset.lado; S.aba = ''; desenha(); }));
    raiz.querySelectorAll('[data-aba]').forEach((b) => b.addEventListener('click', () => { S.aba = b.dataset.aba; desenha(); }));
    const corr = document.getElementById('itCorr');
    if (corr) corr.addEventListener('click', gerar);
  }

  async function escolher(qual) {
    const r = await window.fiscocont.itens.escolher(qual);
    if (r.error) { if (window.toast) toast(r.error, true); return; }
    if (r.canceled) return;
    if (qual === 'dominio') S.dom = r; else S.cli = r;
    S.res = null; desenha();
  }

  async function analisar() {
    if (!S.cli || !S.dom || S.busy) return;
    S.busy = true; S.res = null; S.gerado = null; desenha();
    try {
      const r = await window.fiscocont.itens.analisar({ cliente: S.cli.path, dominio: S.dom.path });
      S.res = r.error ? { erro: r.error } : r.res;
      S.lado = 'ent'; S.aba = '';
    } catch (err) { S.res = { erro: 'Falha na análise: ' + (err.message || err) }; }
    S.busy = false; desenha();
  }

  async function gerar() {
    if (S.gerando) return;
    S.gerando = true; desenha();
    try {
      const r = await window.fiscocont.itens.corrigir({ cliente: S.cli.path, dominio: S.dom.path });
      if (r.error) { if (window.toast) toast(r.error, true); } else if (!r.canceled) S.gerado = r;
    } catch (err) { if (window.toast) toast('Falha ao gerar: ' + (err.message || err), true); }
    S.gerando = false; desenha();
  }

  window._itensEntrar = desenha;
})();
