'use strict';
// Débitos e DARE · SEFIN-RO — débitos em aberto do exercício de todas as empresas vinculadas ao contador, com a geração do
// DARE (data de pagamento escolhida aqui) e do extrato, salvos na pasta da empresa. A tela fala sempre em "o sistema".
// Usa o mesmo e-CPF do contador escolhido no Fisconforme.
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const R = { aba: 'aberto', nAberto: null, pg: null, ano: String(new Date().getFullYear()), d: null, filtro: 'todos', emp: '', rec: '', busca: '', dia: '', grp: '', anim: false, sel: new Set(), mostrar: 150, semCert: false, est: null };
  const brl = (v) => (Number(v) || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const fmtCnpj = (c) => String(c || '').replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5');
  const hoje0 = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; };
  const dt = (br) => { const m = String(br || '').match(/^(\d{2})\/(\d{2})\/(\d{4})$/); return m ? new Date(+m[3], +m[2] - 1, +m[1]) : null; };
  // data e hora em que a empresa foi consultada no portal (consultadoEm; nas consultas antigas, o início da consulta)
  const qdo = (iso) => { const d = iso ? new Date(iso) : null; if (!d || isNaN(d)) return '';
    const p2 = (n) => String(n).padStart(2, '0'); return `${p2(d.getDate())}/${p2(d.getMonth() + 1)}/${d.getFullYear()} às ${p2(d.getHours())}:${p2(d.getMinutes())}`; };
  const br = (d) => `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}`;
  const DSEM = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
  const MES = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
  const chave = (x) => `${x.ie}|${x.nr}|${x.parc || '00'}`;
  const ICONE = '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2.5" fill="#fff"/><path d="M8 8h8M8 12h5M8 16h8" stroke="#1d4ed8" stroke-width="1.8" stroke-linecap="round"/></svg>';
  let desliga = null;

  // ------------------------------------------------------------------ entrada
  async function entrar() {
    const raiz = $('#drRaiz');
    raiz.innerHTML = '<div class="lic-empty">Conferindo o certificado do contador…</div>';
    const est = await window.fiscocont.fisconforme.estado();
    if (est && est.error) { raiz.innerHTML = `<div class="lic-empty">${e(est.error)}</div>`; return; }
    R.est = est; R.semCert = !est.escolhido;
    if (!desliga && window.fiscocont.dare.onEmpresa) {
      // cada empresa consultada já aparece na tela (sem esperar a lista inteira)
      let t = null;
      window.fiscocont.dare.onEmpresa((x) => { clearTimeout(t); t = setTimeout(() => atualizaAoVivo(x), 1000); });
    }
    if (!desliga) desliga = window.fiscocont.dare.onProgresso((p) => {
      R.progTxt = p.fim ? '' : (p.txt || R.progTxt || '');
      const el = $('#drProg'); if (!el) return;
      el.hidden = !!p.fim; el.querySelector('span').textContent = p.txt || '';
      const mb = $('#drMProg'); if (mb && p.txt) mb.textContent = p.txt;
    });
    await carregar();
  }

  async function atualizaAoVivo(x) {
    if (!R.consultando) return;
    if (x.tipo === 'debitos' && R.aba !== 'pagos' && String(x.ano) === String(R.ano)) {
      const d = await window.fiscocont.dare.dados(R.ano);
      if (d && !d.error && R.aba !== 'pagos') { R.d = d; R.anim = false; desenhar(); }
    } else if (x.tipo === 'pagos' && R.aba === 'pagos' && R.pg && x.mes === R.pg.mes) {
      const d = await window.fiscocont.dare.dadosPagos(R.pg.mes);
      if (d && !d.error && R.aba === 'pagos') { R.pg.d = d; desenharPagos(); }
    }
  }

  async function carregar() {
    if (R.aba === 'pagos') { carregarPagos(); return; }
    const d = await window.fiscocont.dare.dados(R.ano);
    if (d && d.error) { $('#drRaiz').innerHTML = `<div class="lic-empty">${e(d.error)}</div>`; return; }
    R.d = d; R.anim = true;
    badge();
    if (R.semCert && !d.meta) { semCertificado(); return; }
    desenhar();
  }

  function cabecalho(dir, subt) {
    const est = (R.est && R.est.escolhido) || (R.d && R.d.meta && R.d.meta.contador) || { nome: 'contador' };
    return `<div class="fc-hd"><div class="fc-tit"><div class="dr-logo">${ICONE}</div><div><span class="fc-tag">SEFIN-RO · PORTAL DO CONTRIBUINTE</span><h2>Débitos e DARE</h2>
      <p>${subt ? e(subt) : 'Débitos em aberto de todas as empresas vinculadas ao contador'} · ${e(est.nome || 'contador')} (e-CPF)${subt ? '' : ` · exercício ${e(R.ano)}`}</p></div></div>${dir || ''}</div>`;
  }

  function semCertificado() {
    const est = R.est;
    $('#drRaiz').innerHTML = `${cabecalho()}${abas()}<div class="fc-alerta"><b>${est.certs.length ? 'Escolha o certificado do contador no Fisconforme' : 'Certificado do contador não encontrado neste computador'}</b>
      <p>${est.certs.length ? 'Há mais de um e-CPF instalado. Abra o módulo Fisconforme, escolha o do contador e volte aqui.'
        : 'O sistema consulta o Portal do Contribuinte com o <b>e-CPF do contador</b> instalado no Windows. Instale o certificado neste computador e abra o módulo de novo.'} Nada foi consultado.</p>
      <button class="act inv-export" id="drRever">Conferir de novo</button></div>`;
    $('#drRever').onclick = entrar;
    ligaAbas();
  }

  // ------------------------------------------------------------------ dados → linhas
  function linhas() {
    const out = [];
    const h = hoje0();
    (R.d.emps || []).forEach((m) => (m.debitos || []).forEach((x) => {
      const v = dt(x.venc);
      const dias = v ? Math.round((v - h) / 864e5) : null;
      const g = (m.gerados || {})[`${x.nr}_${x.parc || '00'}`] || null;
      out.push({ ...x, ie: m.ie, nome: m.nome, razao: m.razao, cnpj: m.cnpj, ano: m.ano, dias, ger: g, qd: m.consultadoEm || m.lidoEm || '' });
    }));
    return out.sort((a, b) => (a.dias ?? 9e9) - (b.dias ?? 9e9) || a.nome.localeCompare(b.nome));
  }
  const sit = (x) => x.dias == null ? ['—', 'fo'] : x.dias < 0 ? [`Vencido · ${-x.dias} dia${x.dias === -1 ? '' : 's'}`, 'in']
    : x.dias === 0 ? ['Vence hoje', 'in'] : x.dias <= 7 ? [`Vence em ${x.dias} dia${x.dias === 1 ? '' : 's'}`, 'pe'] : ['A vencer', 'ok'];
  const passa = (x) => {
    if (R.filtro === 'venc' && !(x.dias < 0)) return false;
    if (R.filtro === 'sete' && !(x.dias >= 0 && x.dias <= 7)) return false;
    if (R.filtro === 'avencer' && !(x.dias > 7)) return false;
    if (R.filtro === 'gerados' && !x.ger) return false;
    if (R.dia && x.venc !== R.dia) return false;
    if (R.grp && R._raiz && R._raiz(x) !== R.grp) return false;
    if (R.emp && x.ie !== R.emp) return false;
    if (R.rec && x.rec !== R.rec) return false;
    if (R.busca) { const b = R.busca.toLowerCase(); if (![x.nome, x.ie, x.nr, x.comp, x.cnpj].join(' ').toLowerCase().includes(b)) return false; }
    return true;
  };

  // ------------------------------------------------------------------ painel
  function desenhar() {
    const { meta, emps } = R.d;
    const L = linhas();
    const soma = (a) => a.reduce((s, x) => s + (x.valorN || 0), 0);
    const venc = L.filter((x) => x.dias < 0), sete = L.filter((x) => x.dias >= 0 && x.dias <= 7), avencer = L.filter((x) => x.dias > 7);
    const empsDeb = new Set(L.map((x) => x.ie));
    const mesAt = new Date().toISOString().slice(0, 7);
    const gerMes = L.filter((x) => x.ger && String(x.ger.em || '').slice(0, 7) === mesAt).length;
    const falhas = (emps || []).filter((m) => m.erro);
    const quando = meta ? new Date(meta.ultimaLeitura).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '';
    const anos = [0, 1, 2].map((k) => String(new Date().getFullYear() - k));
    const vis = L.filter(passa);
    const recs = [...new Set(L.map((x) => x.rec))].sort();
    const listaEmp = [...new Map(L.map((x) => [x.ie, x.nome])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
    const selTot = soma(L.filter((x) => R.sel.has(chave(x))));
    const podeSefin = !R.semCert;
    const anima = R.anim; R.anim = false;                      // movimento só ao abrir/atualizar, não a cada filtro
    const est = (R.est && R.est.escolhido) || (meta && meta.contador) || { nome: 'contador' };

    // vencidos por tempo de atraso
    const faixas = [['até 30 dias', 0, 30, '#fbbf24'], ['31 a 60 dias', 31, 60, '#fb923c'], ['61 a 90 dias', 61, 90, '#f43f5e'], ['mais de 90 dias', 91, 1e9, '#9f1239']]
      .map(([t, a, b, c]) => { const l = venc.filter((x) => -x.dias >= a && -x.dias <= b); return { t, c, v: soma(l), n: l.length, a, b }; });
    const totV = Math.max(0.01, soma(venc));

    // ranking: matriz e filiais juntas (mesma raiz de CNPJ; sem CNPJ, mesmo nome)
    const raiz = (x) => (x.cnpj && x.cnpj.length >= 8 ? x.cnpj.slice(0, 8) : 'N' + String(x.nome || '').toUpperCase().replace(/[^A-Z0-9]/g, ''));
    const grupos = new Map();
    L.forEach((x) => {
      const k = raiz(x);
      if (!grupos.has(k)) grupos.set(k, { k, nome: x.nome, ies: new Set(), v: 0, n: 0, vencido: 0, prox: null });
      const g = grupos.get(k); g.ies.add(x.ie); g.v += x.valorN || 0; g.n++;
      if (x.dias < 0) g.vencido += x.valorN || 0;
      else if (x.dias != null && (!g.prox || x.dias < g.prox.dias)) g.prox = x;
      if (/^\d{8}0001/.test(x.cnpj || '')) g.nome = x.nome;      // nome da matriz
    });
    const topG = [...grupos.values()].sort((a, b) => b.v - a.v).slice(0, 8);
    const mxG = Math.max(1, ...topG.map((g) => g.v));

    // próximos 30 dias: valor por dia de vencimento
    const h0 = hoje0();
    const dias30 = Array.from({ length: 30 }, (_, i) => { const d = new Date(h0.getTime() + i * 864e5); return { d, s: br(d), v: 0, n: 0 }; });
    const porDia = new Map(dias30.map((x) => [x.s, x]));
    L.forEach((x) => { const o = porDia.get(x.venc); if (o) { o.v += x.valorN || 0; o.n++; } });
    const mxD = Math.max(1, ...dias30.map((x) => x.v));
    const picos = new Set([...dias30].filter((x) => x.v > 0).sort((a, b) => b.v - a.v).slice(0, 3).map((x) => x.s));
    const tot30 = dias30.reduce((s, x) => s + x.v, 0);

    const cnt = (v, moeda = true) => anima ? `data-cnt="${v}"${moeda ? '' : ' data-int="1"'}` : '';
    const heroTopo = `<div class="dr-hero${anima ? ' dr-in' : ''}">
      <div class="dr-hl"><div class="dr-ht"><div class="dr-hico">${ICONE}</div><div><span>SEFIN-RO · DÉBITOS E DARE · EXERCÍCIO ${e(R.ano)}</span>
        <p>${meta ? `Total em aberto nas ${meta.empresas || (emps || []).length} empresas consultadas` : 'Débitos em aberto das empresas vinculadas ao contador'} · ${e(est.nome || 'contador')} (e-CPF)</p></div></div>
        ${meta ? `<div class="dr-big"><b ${cnt(soma(L))}>${brl(soma(L))}</b><small>${L.length} débito(s) · ${empsDeb.size} empresa(s)</small></div>
        <div class="dr-hk">
          <button data-f="venc" class="${R.filtro === 'venc' ? 'on' : ''}"><b ${cnt(soma(venc))}>${brl(soma(venc))}</b><span>Vencidos · ${venc.length}</span></button>
          <button data-f="sete" class="${R.filtro === 'sete' ? 'on' : ''}"><b ${cnt(soma(sete))}>${brl(soma(sete))}</b><span>Vencem em 7 dias · ${sete.length}</span></button>
          <button data-f="avencer" class="${R.filtro === 'avencer' ? 'on' : ''}"><b ${cnt(soma(avencer))}>${brl(soma(avencer))}</b><span>A vencer · ${avencer.length}</span></button>
          <button data-f="gerados" class="${R.filtro === 'gerados' ? 'on' : ''}"><b ${cnt(gerMes, false)}>${gerMes}</b><span>DARE${gerMes === 1 ? '' : 's'} gerado${gerMes === 1 ? '' : 's'} no mês</span></button>
        </div>` : ''}</div>
      <div class="dr-hr"><div class="dr-hb"><select id="drAno">${anos.map((a) => `<option ${a === R.ano ? 'selected' : ''}>${a}</option>`).join('')}</select>
        ${meta ? '<button id="drPdf">Exportar PDF</button>' : ''}
        <button class="g" id="drLer"${podeSefin ? (R.consultando ? ' disabled' : '') : ' disabled title="Precisa do e-CPF do contador instalado neste computador"'}>${R.consultando ? 'Consultando…' : '▶ Consultar débitos'}</button></div>
        ${meta ? `<div class="dr-ag"><h4>Vencidos por tempo de atraso</h4>
          <div class="dr-stk">${faixas.map((f, i) => `<i style="width:${(f.v / totV * 100).toFixed(2)}%;background:${f.c};animation-delay:${0.25 + i * 0.12}s" title="${f.t}: ${brl(f.v)} · ${f.n} débito(s)"></i>`).join('')}</div>
          <div class="dr-lg">${faixas.map((f) => `<div><span><i style="background:${f.c}"></i>${f.t}</span><b>${brl(f.v)}</b></div>`).join('')}</div>
          <small>Última consulta ${e(quando)}${meta.por ? ' · ' + e(meta.por) : ''}<br>Consulta automática todos os dias: 07:45 · 09:45 · 11:45 · 13:45 · 15:45 · 17:45</small></div>` : ''}</div></div>`;

    $('#drRaiz').innerHTML = `${abas(L.length)}${heroTopo}
      <div class="fc-prog" id="drProg"${R.consultando ? '' : ' hidden'}><i></i><span>${e(R.consultando ? (R.progTxt || '') : '')}</span></div>
      ${R.semCert ? '<div class="fc-alerta" style="margin-bottom:12px"><b>O certificado do contador não está instalado neste computador.</b> Você está vendo a última consulta salva. Para consultar de novo ou gerar DARE e extrato, use um computador com o e-CPF do contador instalado.</div>' : ''}
      ${!meta ? `<div class="fc-vazio"><b>Nenhuma consulta em ${e(R.ano)} ainda.</b> Clique em “Consultar débitos”: o sistema entra no Portal do Contribuinte com o e-CPF do contador e consulta o exercício de todas as empresas da lista (leva alguns minutos).</div>` : `
      ${falhas.length ? `<div class="fc-aviso" style="margin:0 0 12px">Não consegui consultar ${falhas.length} empresa(s) na última consulta: ${falhas.slice(0, 6).map((m) => e(m.nome)).join(', ')}${falhas.length > 6 ? '…' : ''}. Elas entram de novo na próxima consulta.</div>` : ''}
      ${L.length ? `<div class="dr-g2${anima ? ' dr-in' : ''}">
        <div class="fc-card"><h3>Maiores valores em aberto <small>· matriz e filiais juntas</small></h3>
          ${topG.map((g, i) => `<div class="dr-rk" data-grp="${e(g.k)}" style="animation-delay:${0.15 + i * 0.06}s"><span class="dr-rn">${i + 1}</span>
            <div><b>${e(g.nome)}</b><small>${g.ies.size} inscriç${g.ies.size === 1 ? 'ão' : 'ões'} · ${g.n} débito(s)${g.vencido ? ` · <em>${brl(g.vencido)} vencido</em>` : g.prox ? ` · próximo ${e(g.prox.venc.slice(0, 5))}` : ''}</small></div>
            <i class="dr-rb"><em style="width:${(g.v / mxG * 100).toFixed(1)}%;animation-delay:${0.3 + i * 0.06}s"></em></i><strong>${brl(g.v)}</strong></div>`).join('')}</div>
        <div class="fc-card"><h3>Próximos 30 dias <small>· ${brl(tot30)} por dia de vencimento</small></h3>
          <div class="dr-tl">${dias30.map((x, i) => `<button class="${picos.has(x.s) ? 'pico' : ''} ${i === 0 ? 'hj' : ''} ${R.dia === x.s ? 'on' : ''}" data-dia="${x.s}" title="${x.s} · ${x.n ? `${brl(x.v)} · ${x.n} débito(s)` : 'nenhum vencimento'}">
            <i style="height:${x.v ? Math.max(4, x.v / mxD * 100) : 2}%;animation-delay:${0.2 + i * 0.025}s"></i></button>`).join('')}</div>
          <div class="dr-tlx">${dias30.map((x, i) => `<span>${i === 0 ? 'hoje' : (i % 5 === 0 || i === 29) ? x.s.slice(0, 5) : ''}</span>`).join('')}</div>
          <div class="fc-sub" style="margin-top:8px">Laranja: dias de maior valor · clique num dia para ver só os débitos daquele vencimento.</div></div>
      </div>` : ''}
      <div class="fc-card">
        <div class="fc-flt">
          ${[['todos', `Todos · ${L.length}`], ['venc', `Vencidos · ${venc.length}`], ['sete', `Vencem em 7 dias · ${sete.length}`], ['avencer', `A vencer · ${avencer.length}`], ['gerados', `DARE gerado · ${L.filter((x) => x.ger).length}`]]
            .map(([k, t]) => `<button class="fc-f ${R.filtro === k && !R.dia && !R.grp ? 'on' : ''}" data-f="${k}">${t}</button>`).join('')}
          ${R.dia ? `<button class="fc-f on" id="drDiaX">Vencimento ${e(R.dia)} ✕</button>` : ''}
          ${R.grp ? `<button class="fc-f on" id="drGrpX">${e((grupos.get(R.grp) || {}).nome || 'empresa')} ✕</button>` : ''}
          <select class="fc-sel" id="drEmp"><option value="">Todas as empresas</option>${listaEmp.map(([ie, n]) => `<option value="${e(ie)}" ${R.emp === ie ? 'selected' : ''}>${e(n)} · IE ${e(ie)}</option>`).join('')}</select>
          <select class="fc-sel" id="drRec"><option value="">Todas as receitas</option>${recs.map((r) => `<option ${R.rec === r ? 'selected' : ''}>${e(r)}</option>`).join('')}</select>
          <input class="fc-sel" id="drBusca" placeholder="Buscar empresa, IE ou nº do lançamento" value="${e(R.busca)}">
        </div>
        ${R.sel.size ? `<div class="dr-lote"><span>${R.sel.size} débito(s) selecionado(s) · ${brl(selTot)}</span><span><button class="fc-b" id="drLimpa">Limpar</button><button class="act inv-export fc-go" id="drLote"${podeSefin ? '' : ' disabled'}>Gerar DARE dos selecionados</button></span></div>` : ''}
        ${vis.length ? `<table class="fc-tab dr-tab"><thead><tr><th><input type="checkbox" id="drTodos" ${vis.length && vis.every((x) => R.sel.has(chave(x))) ? 'checked' : ''}></th><th>Empresa</th><th>Lançamento / parc.</th><th>Referência</th><th>Receita</th><th>Vencimento</th><th class="dr-n">Valor</th><th>Situação</th><th>DARE</th><th>Extrato</th></tr></thead><tbody>
          ${vis.slice(0, R.mostrar).map((x) => { const [st, cl] = sit(x); const k = chave(x); return `<tr class="${R.sel.has(k) ? 'fc-on' : ''}">
            <td><input type="checkbox" data-sel="${e(k)}" ${R.sel.has(k) ? 'checked' : ''}${x.temDare === false ? ' disabled' : ''}></td>
            <td><b>${e(x.nome)}</b><small>IE ${e(x.ie)}${x.cnpj ? ' · CNPJ ' + fmtCnpj(x.cnpj) : ''}</small>${x.qd ? `<small class="dr-qd">🕒 Consultado em ${qdo(x.qd)}</small>` : ''}</td>
            <td>${e(x.nr)}<small>parcela ${e(x.parc || '00')}</small></td><td>${e(x.ref)}</td><td>${e(x.rec)}</td><td>${e(x.venc)}</td>
            <td class="dr-n"><b>${brl(x.valorN)}</b>${x.valorAtuN ? `<small>atualizado ${brl(x.valorAtuN)}</small>` : ''}</td>
            <td><span class="fc-c ${cl}">${st}</span>${x.sit && !/n[aã]o pago/i.test(x.sit) ? `<small>${e(x.sit)}</small>` : ''}</td>
            <td>${x.temDare === false ? '<span class="fc-sub">—</span>' : `<button class="dr-bt" data-dare="${e(k)}"${podeSefin ? '' : ' disabled'}>Gerar DARE</button>`}
              ${x.ger && x.ger.arquivo ? `<small class="dr-ok"><a href="#" data-abrir="${e(x.ger.arquivo)}">✓ gerado ${e(String(x.ger.em || '').slice(8, 10) + '/' + String(x.ger.em || '').slice(5, 7))} · p/ ${e(String(x.ger.data || '').slice(0, 5))}</a></small>` : ''}</td>
            <td>${x.temExt === false ? '<span class="fc-sub">—</span>' : `<button class="dr-bt ex" data-ext="${e(k)}"${podeSefin ? '' : ' disabled'}>Extrato</button>`}
              ${x.ger && x.ger.extrato ? `<small class="dr-ok"><a href="#" data-abrir="${e(x.ger.extrato)}">✓ salvo</a></small>` : ''}</td></tr>`; }).join('')}
        </tbody></table>${vis.length > R.mostrar ? `<button class="fc-b" id="drMais" style="margin-top:10px">Mostrar mais ${Math.min(150, vis.length - R.mostrar)}</button>` : ''}`
        : `<div class="fc-sub" style="padding:14px 4px">${L.length ? 'Nenhum débito com esses filtros.' : `Nenhum débito em aberto em ${e(R.ano)} nas empresas consultadas.`}</div>`}
        <div class="fc-sub dr-pasta">📁 Os DAREs e extratos são salvos em <b>${e(R.d.pasta)}</b>\\&lt;empresa&gt; - IE &lt;inscrição&gt;</div>
      </div>`}`;
    if (anima) contar();
    ligar(L, raiz);
  }

  // números do topo contando até o valor (só na abertura)
  function contar() {
    document.querySelectorAll('#drRaiz [data-cnt]').forEach((el) => {
      const fim = +el.dataset.cnt, inteiro = !!el.dataset.int; let t0 = null;
      const fmt = (v) => inteiro ? String(Math.round(v)) : brl(v);
      const passo = (t) => { if (!t0) t0 = t; const k = Math.min(1, (t - t0) / 1100); el.textContent = fmt(fim * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(passo); };
      el.textContent = fmt(0); requestAnimationFrame(passo);
    });
  }

  function ligar(L, raiz) {
    ligaAbas();
    $('#drLer').onclick = consultar;
    $('#drAno').onchange = (ev) => { R.ano = ev.target.value; R.sel.clear(); carregar(); };
    if (!R.d.meta) return;
    if ($('#drPdf')) $('#drPdf').onclick = exportar;
    R._raiz = raiz;
    const rola = () => { const t = document.querySelector('#drRaiz .dr-tab, #drRaiz .fc-flt'); if (t) t.scrollIntoView({ behavior: 'smooth', block: 'start' }); };
    document.querySelectorAll('[data-f]').forEach((b) => b.onclick = () => { const no = b.closest('.dr-hk'); R.filtro = no && R.filtro === b.dataset.f ? 'todos' : b.dataset.f; R.dia = ''; R.grp = ''; R.mostrar = 150; desenhar(); if (no) rola(); });
    document.querySelectorAll('[data-dia]').forEach((b) => b.onclick = () => { R.dia = R.dia === b.dataset.dia ? '' : b.dataset.dia; R.filtro = 'todos'; R.grp = ''; R.mostrar = 150; desenhar(); if (R.dia) rola(); });
    document.querySelectorAll('[data-grp]').forEach((b) => b.onclick = () => { R.grp = R.grp === b.dataset.grp ? '' : b.dataset.grp; R.filtro = 'todos'; R.dia = ''; R.mostrar = 150; desenhar(); if (R.grp) rola(); });
    if ($('#drDiaX')) $('#drDiaX').onclick = () => { R.dia = ''; desenhar(); };
    if ($('#drGrpX')) $('#drGrpX').onclick = () => { R.grp = ''; desenhar(); };
    if ($('#drEmp')) $('#drEmp').onchange = (ev) => { R.emp = ev.target.value; desenhar(); };
    if ($('#drRec')) $('#drRec').onchange = (ev) => { R.rec = ev.target.value; desenhar(); };
    const bu = $('#drBusca');
    if (bu) { let t; bu.oninput = () => { clearTimeout(t); t = setTimeout(() => { R.busca = bu.value.trim(); desenhar(); const n = $('#drBusca'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 250); }; }
    const por = new Map(L.map((x) => [chave(x), x]));
    document.querySelectorAll('[data-sel]').forEach((c) => c.onchange = () => { c.checked ? R.sel.add(c.dataset.sel) : R.sel.delete(c.dataset.sel); desenhar(); });
    if ($('#drTodos')) $('#drTodos').onchange = (ev) => { L.filter(passa).filter((x) => x.temDare !== false).forEach((x) => ev.target.checked ? R.sel.add(chave(x)) : R.sel.delete(chave(x))); desenhar(); };
    if ($('#drLimpa')) $('#drLimpa').onclick = () => { R.sel.clear(); desenhar(); };
    if ($('#drLote')) $('#drLote').onclick = () => gerar([...R.sel].map((k) => por.get(k)).filter(Boolean));
    if ($('#drMais')) $('#drMais').onclick = () => { R.mostrar += 150; desenhar(); };
    document.querySelectorAll('[data-dare]').forEach((b) => b.onclick = () => gerar([por.get(b.dataset.dare)]));
    document.querySelectorAll('[data-ext]').forEach((b) => b.onclick = () => baixarExtrato(por.get(b.dataset.ext)));
    document.querySelectorAll('[data-abrir]').forEach((a) => a.onclick = async (ev) => { ev.preventDefault(); const r = await window.fiscocont.dare.abrir(a.dataset.abrir); if (r && r.error) toast(r.error, true); });
  }

  async function consultar() {
    if (R.semCert) return;
    const btn = $('#drLer'); btn.disabled = true;
    R.consultando = true; R.progTxt = 'Entrando no portal da SEFIN…';
    const prog = $('#drProg'); if (prog) { prog.hidden = false; prog.querySelector('span').textContent = R.progTxt; }
    const r = await window.fiscocont.dare.ler(R.ano);
    R.consultando = false; R.progTxt = '';
    const b2 = $('#drLer'); if (b2) { b2.disabled = false; b2.textContent = '▶ Consultar débitos'; }
    const p2 = $('#drProg'); if (p2) p2.hidden = true;
    if (r && r.error) { toast(r.error, true); return; }
    toast(`Consulta concluída: ${r.comDebito} empresa(s) com débito · ${brl(r.total)}${r.falhas ? ` · ${r.falhas} sem resposta` : ''}.`);
    await carregar();
  }

  async function baixarExtrato(x) {
    if (!x) return;
    const prog = $('#drProg'); if (prog) { prog.hidden = false; prog.querySelector('span').textContent = 'Baixando o extrato…'; }
    const r = await window.fiscocont.dare.extrato({ ie: x.ie, nome: x.nome, razao: x.razao, cnpj: x.cnpj, venc: x.venc, nr: x.nr, parc: x.parc || '00', rec: x.rec, ano: x.ano });
    if (prog) prog.hidden = true;
    if (r && r.error) { toast(r.error, true); return; }
    toast('Extrato salvo na pasta da empresa.');
    window.fiscocont.dare.abrir(r.arquivo);
    carregar();
  }

  // ------------------------------------------------------------------ gerar DARE (um ou vários)
  const M = { lista: [], i: 0, data: '', comExt: true, abrir: false, feitos: [], p: null };
  const fecha = () => { const o = $('#drOv'); if (o) o.remove(); };
  function moldura(x, corpo, rodape) {
    let o = $('#drOv');
    if (!o) { o = document.createElement('div'); o.id = 'drOv'; o.className = 'dr-ov'; document.body.appendChild(o); }
    const n = M.lista.length;
    o.innerHTML = `<div class="dr-md"><div class="dr-mh"><small>GERAR DARE · SEFIN-RO${n > 1 ? ` · ${M.i + 1} DE ${n}` : ''}</small><h2>${e(x.nome)}</h2>
      <p>IE ${e(x.ie)} · Lançamento ${e(x.nr)} · parcela ${e(x.parc || '00')} · Receita ${e(x.rec)} · Ref. ${e(x.ref)}</p></div>
      <div class="dr-mb">${corpo}</div><div class="dr-mf">${rodape}</div></div>`;
    return o;
  }
  function carregando(x, txt) {
    moldura(x, `<div class="dr-esp"><i></i><span id="drMProg">${e(txt)}</span></div>`, '<button class="act inv-export" id="drCan">Cancelar</button>');
    $('#drCan').onclick = cancelarTudo;
  }
  async function cancelarTudo() { await window.fiscocont.dare.cancelar(); fecha(); if (M.feitos.length) resumoFinal(); carregar(); }

  async function gerar(lista) {
    lista = (lista || []).filter(Boolean);
    if (!lista.length || R.semCert) return;
    Object.assign(M, { lista, i: 0, data: '', feitos: [], p: null });
    abrirAtual();
  }
  async function abrirAtual() {
    const x = M.lista[M.i];
    carregando(x, 'Abrindo o DARE na SEFIN…');
    const p = await window.fiscocont.dare.preparar({ ie: x.ie, nome: x.nome, razao: x.razao, cnpj: x.cnpj, venc: x.venc, nr: x.nr, parc: x.parc || '00', rec: x.rec, ano: x.ano, ref: x.ref });
    if (!$('#drOv')) return;                                   // cancelado no meio
    if (p && p.error) { erroModal(x, p.error); return; }
    M.p = p;
    const hoje = br(hoje0());
    if (!M.data || (p.datas.length && !p.datas.includes(M.data))) M.data = p.datas.includes(hoje) ? hoje : (p.datas[0] || p.atual || hoje);
    // nos seguintes do lote, sem código de segurança e com a mesma data: segue direto
    if (M.i > 0 && !p.temCaptcha && (!p.datas.length || p.datas.includes(M.data))) { emitir(); return; }
    formulario(x);
  }
  function atalhos(x) {
    const p = M.p, h = hoje0();
    const amanha = new Date(h.getTime() + 864e5);
    const sexta = new Date(h); sexta.setDate(h.getDate() + ((5 - h.getDay() + 7) % 7 || 7));
    const cand = [['Hoje', h], ['Amanhã', amanha], ['Sexta', sexta], ['No vencimento', dt(x.venc)]].filter(([, d]) => d && d >= h);
    const vistos = new Set();
    return cand.map(([t, d]) => [t, br(d), d]).filter(([, s]) => (!p.datas.length || p.datas.includes(s)) && !vistos.has(s) && vistos.add(s));
  }
  function formulario(x, msg) {
    const p = M.p;
    const at = atalhos(x);
    const [st, cl] = sit(x);
    const corpo = `<div class="dr-res"><div>Vencimento<b>${e(x.venc)}</b></div><div>Valor lançado<b>${brl(x.valorN)}</b></div><div>Situação<b class="dr-${cl}">${st}</b></div></div>
      <div class="dr-q">Para qual data você quer o DARE?</div>
      ${at.length ? `<div class="dr-ds">${at.map(([t, s, d]) => `<button class="dr-d ${M.data === s ? 'on' : ''}" data-d="${s}">${t}<b>${s.slice(0, 5)} · ${DSEM[d.getDay()]}</b></button>`).join('')}</div>` : ''}
      <div class="dr-cal">${p.datas.length ? `ou escolha a data: <select id="drData">${p.datas.map((s) => `<option ${M.data === s ? 'selected' : ''}>${s}</option>`).join('')}</select>`
        : `data de pagamento: <input type="date" id="drDataLivre" value="${M.data.split('/').reverse().join('-')}">`}</div>
      ${p.temCaptcha ? `<div class="dr-q" style="margin-bottom:6px">Código de segurança da SEFIN</div>
        <div class="dr-cap">${p.captcha ? `<img src="${p.captcha}" alt="código">` : '<span class="fc-sub">a imagem não carregou · clique em ↻</span>'}<input id="drCod" autocomplete="off" spellcheck="false" placeholder="digite o código da imagem"><button class="dr-rf" id="drRf" title="Outro código">↻</button></div>` : ''}
      ${msg ? `<div class="dr-msg">${e(msg)}</div>` : ''}
      <div class="dr-arq"><b>Onde vai salvar</b><br>📁 <code>${e(p.dir)}</code><br>📄 <code>${e(p.dare.split(/[\\/]/).pop())}</code>${M.comExt && x.temExt !== false ? `<br>📄 <code>${e(p.extrato.split(/[\\/]/).pop())}</code>` : ''}</div>
      <label class="dr-op"><input type="checkbox" id="drExt" ${M.comExt ? 'checked' : ''}${x.temExt === false ? ' disabled' : ''}> Baixar também o extrato do lançamento</label>
      <label class="dr-op"><input type="checkbox" id="drAbr" ${M.abrir ? 'checked' : ''}> Abrir o PDF depois de gerar</label>
      <div class="dr-inf">O portal recalcula multa e juros para a data escolhida; o valor final é o que vier no DARE. Se o pagamento ficar para depois dessa data, gere um DARE novo.</div>`;
    moldura(x, corpo, `<button class="act inv-export" id="drCan">${M.lista.length > 1 ? 'Parar' : 'Cancelar'}</button><button class="act inv-export fc-go" id="drOk">Gerar DARE para ${e(M.data)}</button>`);
    document.querySelectorAll('.dr-d').forEach((b) => b.onclick = () => { M.data = b.dataset.d; formulario(x); });
    if ($('#drData')) $('#drData').onchange = (ev) => { M.data = ev.target.value; formulario(x); };
    if ($('#drDataLivre')) $('#drDataLivre').onchange = (ev) => { M.data = ev.target.value.split('-').reverse().join('/'); formulario(x); };
    $('#drExt').onchange = (ev) => { M.comExt = ev.target.checked; formulario(x); };
    $('#drAbr').onchange = (ev) => { M.abrir = ev.target.checked; };
    $('#drCan').onclick = cancelarTudo;
    if ($('#drRf')) $('#drRf').onclick = async () => { const r = await window.fiscocont.dare.novoCodigo(); if (r && r.error) { toast(r.error, true); return; } M.p.captcha = r.captcha; formulario(x); };
    const cod = $('#drCod');
    if (cod) { cod.focus(); cod.onkeydown = (ev) => { if (ev.key === 'Enter') emitir(); }; }
    $('#drOk').onclick = emitir;
  }
  async function emitir() {
    const x = M.lista[M.i];
    const cod = $('#drCod') ? $('#drCod').value.trim() : null;
    if (M.p.temCaptcha && !cod) { toast('Digite o código de segurança da imagem.', true); return; }
    carregando(x, 'Gerando o DARE na SEFIN…');
    const r = await window.fiscocont.dare.emitir({ data: M.data, codigo: cod, comExtrato: M.comExt && x.temExt !== false });
    if (!$('#drOv')) return;
    if (r && r.error) { erroModal(x, r.error); return; }
    if (r && r.codigoErrado) { M.p.captcha = r.captcha; formulario(x, r.msg); return; }
    M.feitos.push({ x, ...r });
    if (r.aviso) toast(r.aviso, true);
    if (M.abrir) window.fiscocont.dare.abrir(r.arquivo);
    M.i++;
    if (M.i < M.lista.length) { abrirAtual(); return; }
    resumoFinal();
    R.sel.clear(); carregar();
  }
  function erroModal(x, msg) {
    moldura(x, `<div class="dr-msg">Não consegui gerar este DARE: ${e(msg)}</div>`,
      `<button class="act inv-export" id="drCan">Fechar</button>${M.lista.length > M.i + 1 ? '<button class="act inv-export" id="drPula">Pular este</button>' : ''}<button class="act inv-export fc-go" id="drDeNovo">Tentar de novo</button>`);
    $('#drCan').onclick = cancelarTudo;
    $('#drDeNovo').onclick = abrirAtual;
    if ($('#drPula')) $('#drPula').onclick = () => { M.i++; abrirAtual(); };
  }
  function resumoFinal() {
    const x = M.lista[Math.min(M.i, M.lista.length - 1)];
    const o = moldura(x, `<div class="dr-q">${M.feitos.length} DARE(s) gerado(s) e salvo(s)</div>
      ${M.feitos.map((f) => `<div class="dr-fe"><div><b>${e(f.x.nome)}</b><small>Lançamento ${e(f.x.nr)} · para ${e(f.ateDia || M.data)}${f.total ? ' · ' + e('R$ ' + f.total) : ''}</small></div>
        <span><button class="fc-b" data-abrir="${e(f.arquivo)}">DARE</button>${f.extrato ? `<button class="fc-b" data-abrir="${e(f.extrato)}">Extrato</button>` : ''}</span></div>`).join('')}`,
      '<button class="act inv-export fc-go" id="drFim">Concluir</button>');
    o.querySelector('.dr-mh h2').textContent = M.feitos.length > 1 ? 'DAREs gerados' : 'DARE gerado';
    o.querySelectorAll('[data-abrir]').forEach((b) => b.onclick = async () => { const r = await window.fiscocont.dare.abrir(b.dataset.abrir); if (r && r.error) toast(r.error, true); });
    $('#drFim').onclick = fecha;
  }

  // ------------------------------------------------------------------ abas: Em aberto | Pagos
  function abas(nAberto) {
    if (nAberto != null) R.nAberto = nAberto;
    const nPg = R.pg && R.pg.d ? pgLinhas().length : null;
    const b = (k, t, n) => `<button class="dr-aba ${R.aba === k ? 'on' : ''}" data-aba="${k}">${t}${n != null ? `<i>${n}</i>` : ''}</button>`;
    return `<div class="dr-abas">${b('aberto', 'Em aberto', R.nAberto)}${b('pagos', 'Pagos', nPg)}</div>`;
  }
  function ligaAbas() {
    document.querySelectorAll('#drRaiz [data-aba]').forEach((b) => b.onclick = () => {
      if (R.aba === b.dataset.aba) return;
      R.aba = b.dataset.aba; carregar();
    });
  }

  // ------------------------------------------------------------------ DAREs pagos (Conta Corrente · "00 - PAGO")
  // Pago em = Data Atual. do conta corrente · Valor pago = Valor Atualizado · o número copiado é o Nr. Lançamento.
  const MESES = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];
  const mesTxt = (m) => `${MESES[+m.slice(4) - 1]}/${m.slice(0, 4)}`;
  const semZero = (ie) => String(ie || '').replace(/\D/g, '').replace(/^0+/, '');
  const chPg = (x) => `${x.ie}|${x.nr}|${x.parc || '00'}`;
  function mesPadrao() { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}`; }
  function mesesOpc() {
    const out = [], d = new Date(); d.setDate(1);
    for (let k = 0; k < 13; k++) { out.push(`${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}`); d.setMonth(d.getMonth() - 1); }
    return out;
  }
  // Vencimento em sábado, domingo ou feriado passa para o próximo dia útil — o Conta Corrente aceita o pagamento nesse dia
  // sem juros nem multa (ex.: DARE vencido em 20/11/2026, feriado numa sexta, pago em 23/11 pelo valor lançado).
  // Feriados nacionais (Leis 662/1949, 6.802/1980 e 14.759/2023), Carnaval, Sexta-feira Santa e Corpus Christi (sem
  // expediente bancário) e os feriados do Estado de Rondônia: 04/01 (criação do Estado) e 18/06 (Dia do Evangélico).
  const _ferCache = {};
  function feriados(ano) {
    if (_ferCache[ano]) return _ferCache[ano];
    const a = ano % 19, b = Math.floor(ano / 100), c = ano % 100, d = Math.floor(b / 4), e2 = b % 4, f = Math.floor((b + 8) / 25);
    const g = Math.floor((b - f + 1) / 3), h = (19 * a + b - d - g + 15) % 30, i = Math.floor(c / 4), k = c % 4;
    const l = (32 + 2 * e2 + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451);
    const mes = Math.floor((h + l - 7 * m + 114) / 31), dia = ((h + l - 7 * m + 114) % 31) + 1;
    const pascoa = new Date(ano, mes - 1, dia);
    const mais = (n) => { const x = new Date(pascoa); x.setDate(x.getDate() + n); return x; };
    const nomes = new Map();
    [[1, 1, 'Confraternização Universal'], [1, 4, 'criação do Estado de Rondônia'], [4, 21, 'Tiradentes'], [5, 1, 'Dia do Trabalho'],
      [6, 18, 'Dia do Evangélico (RO)'], [9, 7, 'Independência'], [10, 12, 'Nossa Senhora Aparecida'], [11, 2, 'Finados'],
      [11, 15, 'Proclamação da República'], [11, 20, 'Consciência Negra'], [12, 25, 'Natal']]
      .forEach(([mm, dd, n]) => nomes.set(new Date(ano, mm - 1, dd).toDateString(), n));
    [[-48, 'Carnaval'], [-47, 'Carnaval'], [-2, 'Sexta-feira Santa'], [60, 'Corpus Christi']].forEach(([n, t]) => nomes.set(mais(n).toDateString(), t));
    _ferCache[ano] = nomes;
    return nomes;
  }
  function naoUtil(d) {
    const f = feriados(d.getFullYear()).get(d.toDateString());
    const fds = d.getDay() === 0 ? 'domingo' : d.getDay() === 6 ? 'sábado' : '';
    return f ? f + (fds ? `, ${fds}` : '') : fds;
  }
  function proxUtil(v) {
    const motivo = naoUtil(v);
    if (!motivo) return { d: v, motivo: '' };
    const d = new Date(v);
    do { d.setDate(d.getDate() + 1); } while (naoUtil(d));
    const extra = d.getDay() === 1 && v.getDay() === 5 ? ' e fim de semana' : '';
    return { d, motivo: motivo + extra };
  }
  const fmtD = (d) => `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}`;
  function pgSit(x) {
    if (x.parc && !/^0+$/.test(x.parc)) return [`parcela ${+x.parc}`, 'pc'];
    const p = dt(x.pagoEm), v = dt(x.venc);
    if (p && v && p > v) {
      const u = proxUtil(v);
      if (p <= u.d) return ['em dia', 'ed', `vencimento passou para ${fmtD(u.d)} (${u.motivo})`];
      const n = Math.round((p - v) / 864e5);
      return [`em atraso · ${n} dia${n === 1 ? '' : 's'}`, 'at'];
    }
    return ['em dia', 'ed'];
  }
  function pgLinhas() {
    const d = R.pg.d, out = [];
    (d.emps || []).forEach((m) => (m.pagos || []).forEach((x) => {
      const k = `${x.nr}_${x.parc || '00'}`;
      out.push({ ...x, ie: m.ie, nome: m.nome, razao: m.razao, cnpj: m.cnpj, mes: m.mes, qd: m.consultadoEm || m.lidoEm || '',
        ger: (d.gerados || {})[`${semZero(m.ie)}|${k}`] || null, ext: (m.extratos || {})[k] || null });
    }));
    return out;
  }
  const pgPassa = (x) => {
    const P = R.pg;
    if (P.emp && x.ie !== P.emp) return false;
    if (P.rec && x.rec !== P.rec) return false;
    if (P.sit) { const c = pgSit(x)[1]; if (P.sit === 'ger' ? !x.ger : c !== P.sit) return false; }
    if (P.busca) { const b = P.busca.toLowerCase(); if (![x.nome, x.ie, x.nr, x.comp, x.cnpj, x.rec].join(' ').toLowerCase().includes(b)) return false; }
    return true;
  };

  async function carregarPagos() {
    if (!R.pg) R.pg = { mes: mesPadrao(), d: null, emp: '', rec: '', sit: '', busca: '', cop: new Set() };
    $('#drRaiz').innerHTML = `${cabecalho('', 'Lançamentos com situação "00 - PAGO" no Conta Corrente de todas as empresas vinculadas ao contador')}${abas()}<div class="lic-empty">Carregando os pagos de ${e(mesTxt(R.pg.mes))}…</div>`;
    ligaAbas();
    const d = await window.fiscocont.dare.dadosPagos(R.pg.mes);
    if (R.aba !== 'pagos') return;
    if (d && d.error) { $('#drRaiz').innerHTML = `<div class="lic-empty">${e(d.error)}</div>`; return; }
    R.pg.d = d;
    desenharPagos();
  }

  function desenharPagos() {
    const P = R.pg, d = P.d, meta = d.meta;
    const L = pgLinhas();
    const vis = L.filter(pgPassa);
    const soma = (a, k = 'pagoN') => a.reduce((s, x) => s + (x[k] || 0), 0);
    const ed = vis.filter((x) => pgSit(x)[1] === 'ed'), at = vis.filter((x) => pgSit(x)[1] === 'at'), pc = vis.filter((x) => pgSit(x)[1] === 'pc');
    const empsVis = new Set(vis.map((x) => x.ie));
    const listaEmp = [...new Map((d.emps || []).filter((m) => (m.pagos || []).length).map((m) => [m.ie, m.nome])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
    const recs = [...new Set(L.map((x) => x.rec))].sort();
    const falhas = (d.emps || []).filter((m) => m.erro);
    const podeSefin = !R.semCert;
    const quando = meta && meta.ultimaLeitura ? new Date(meta.ultimaLeitura).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '';
    const empSel = P.emp ? listaEmp.find(([ie]) => ie === P.emp) : null;
    const pcTxt = pc.length === 1 ? `parcela ${+pc[0].parc} · ${brl(pc[0].pagoN)}` : `${brl(soma(pc))}`;

    // por empresa, na ordem do nome; dentro, por vencimento
    const porE = new Map();
    vis.forEach((x) => { if (!porE.has(x.ie)) porE.set(x.ie, { nome: x.razao || x.nome, ie: x.ie, cnpj: x.cnpj, qd: x.qd, l: [] }); porE.get(x.ie).l.push(x); });
    const grupos = [...porE.values()].sort((a, b) => a.nome.localeCompare(b.nome));
    grupos.forEach((g) => g.l.sort((a, b) => (dt(a.venc) || 0) - (dt(b.venc) || 0) || a.nr.localeCompare(b.nr)));
    const fmtV = (v) => (Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

    const linha = (x) => {
      const [st, cl, obs] = pgSit(x), k = chPg(x), cop = P.cop.has(k);
      return `<tr>
        <td><span class="dp-nr"><b>${e(x.nr)}</b><button class="dp-cp ${cop ? 'ok' : ''}" data-cp="${e(k)}" title="Copiar o número do DARE (Nr. Lançamento)">${cop ? '✓ copiado' : '⧉ copiar'}</button></span>
          <small>parc. ${e(x.parc || '00')} · ref. ${e(x.ref)}</small></td>
        <td><b>${e(x.rec)}</b></td><td>${e(x.venc)}</td><td><b>${e(x.pagoEm)}</b></td>
        <td class="dr-n">${fmtV(x.valorN)}</td><td class="dr-n"><b>${fmtV(x.pagoN)}</b></td>
        <td class="dr-n ${x.acresc > 0 ? 'dp-ac' : ''}">${x.acresc > 0 ? '+ ' + fmtV(x.acresc) : '—'}</td>
        <td><span class="dp-st ${cl}">${st}</span>${obs ? `<small class="dp-pr">${e(obs)}</small>` : ''}${x.ger ? '<small class="dp-ger">✓ gerado pelo sistema</small>' : ''}</td>
        <td>${x.temExt ? `<button class="dr-bt ex" data-pext="${e(k)}"${podeSefin ? '' : ' disabled'}>Exibir</button>` : '<span class="fc-sub">—</span>'}
          ${x.ext && x.ext.arquivo ? `<small class="dr-ok"><a href="#" data-abrir="${e(x.ext.arquivo)}">✓ salvo</a></small>` : ''}</td></tr>`;
    };

    $('#drRaiz').innerHTML = `${cabecalho('', 'Lançamentos com situação "00 - PAGO" no Conta Corrente de todas as empresas vinculadas ao contador')}${abas()}
      <div class="dp-flt">
        <label class="dp-f">Período: <select id="dpMes">${mesesOpc().map((m) => `<option value="${m}" ${m === P.mes ? 'selected' : ''}>${mesTxt(m)}</option>`).join('')}</select></label>
        <label class="dp-f">Empresa: <select id="dpEmp"><option value="">todas</option>${listaEmp.map(([ie, n]) => `<option value="${e(ie)}" ${P.emp === ie ? 'selected' : ''}>${e(n)} · IE ${e(ie)}</option>`).join('')}</select></label>
        <label class="dp-f">Receita: <select id="dpRec"><option value="">todas</option>${recs.map((r) => `<option ${P.rec === r ? 'selected' : ''}>${e(r)}</option>`).join('')}</select></label>
        <label class="dp-f">Situação: <select id="dpSit">${[['', 'todos os pagos'], ['ed', 'em dia'], ['at', 'em atraso'], ['pc', 'parcelamentos'], ['ger', 'gerados pelo sistema']].map(([v, t]) => `<option value="${v}" ${P.sit === v ? 'selected' : ''}>${t}</option>`).join('')}</select></label>
        <input class="dp-f dp-bu" id="dpBusca" placeholder="Buscar empresa, IE ou nº" value="${e(P.busca)}">
        <span class="dp-sp"></span>
        <button class="dp-b o" id="dpCopTodos"${vis.length ? '' : ' disabled'}>⧉ Copiar todos os números</button>
        <button class="dp-b" id="dpLer"${podeSefin ? (R.consultando ? ' disabled' : '') : ' disabled title="Precisa do e-CPF do contador instalado neste computador"'}>↻ ${R.consultando ? 'Atualizando…' : empSel ? 'Atualizar pagos desta empresa' : 'Atualizar pagos'}</button>
      </div>
      <div class="fc-prog" id="drProg"${R.consultando ? '' : ' hidden'}><i></i><span>${e(R.consultando ? (R.progTxt || '') : '')}</span></div>
      ${R.semCert ? '<div class="fc-alerta" style="margin:12px 0 0"><b>O certificado do contador não está instalado neste computador.</b> Você está vendo a última consulta salva. Para atualizar os pagos ou baixar extratos, use um computador com o e-CPF do contador instalado.</div>' : ''}
      ${!meta ? `<div class="fc-vazio" style="margin-top:14px"><b>Nenhuma consulta de pagos em ${e(mesTxt(P.mes))} ainda.</b> Clique em “Atualizar pagos”: o sistema entra no Conta Corrente do Portal do Contribuinte com o e-CPF do contador, consulta o mês de cada empresa com Tipo de Lançamento “Todos” e separa só os lançamentos “00 - PAGO” (leva alguns minutos). Escolha uma empresa no filtro para consultar só ela. A consulta automática dos pagos roda todos os dias às 08:15, 10:15, 12:30, 14:30, 16:15 e 18:00.</div>` : `
      <div class="dp-ks">
        <div class="dp-k" style="--c:#16a34a"><span>Total pago no período</span><b>${brl(soma(vis))}</b><i>${vis.length} lançamento${vis.length === 1 ? '' : 's'} · ${empsVis.size} empresa${empsVis.size === 1 ? '' : 's'}</i></div>
        <div class="dp-k" style="--c:#0ea5e9"><span>Pagos em dia</span><b>${ed.length}</b><i>${brl(soma(ed))}</i></div>
        <div class="dp-k" style="--c:#dc2626"><span>Pagos em atraso</span><b>${at.length}</b><i>${brl(soma(at, 'acresc'))} de juros e multa</i></div>
        <div class="dp-k" style="--c:#7c3aed"><span>Parcelamentos</span><b>${pc.length}</b><i>${pc.length ? pcTxt : '—'}</i></div>
      </div>
      ${falhas.length ? `<div class="fc-aviso" style="margin:12px 0 0">Não consegui consultar ${falhas.length} empresa(s) na última consulta: ${falhas.slice(0, 6).map((m) => e(m.nome)).join(', ')}${falhas.length > 6 ? '…' : ''}. Clique em “Atualizar pagos” para tentar de novo.</div>` : ''}
      ${grupos.length ? grupos.map((g) => `<div class="dp-emp"><div class="dp-eh"><div><b>${e(g.nome)}</b><small>IE ${e(g.ie)}${g.cnpj ? ' · CNPJ ' + fmtCnpj(g.cnpj) : ''}${g.qd ? ` · 🕒 consultado em ${qdo(g.qd)}` : ''}</small></div>
          <div class="dp-et">${L.some((x) => x.ie === g.ie && eh1658(x)) ? `<button class="fc-b dp-dom" data-dom="${e(g.ie)}" title="Lança os DAREs 1658 pagos no período em Movimentos › Outros › Impostos Lançados › Estadual do Domínio">⇢ Lançar antecipados no Domínio</button>` : ''}<button class="fc-b" data-cpemp="${e(g.ie)}">⧉ copiar números desta empresa</button>pago no período <b>${brl(soma(g.l))}</b></div></div>
        <table class="fc-tab dp-tab"><thead><tr><th>Lançamento</th><th>Receita</th><th>Vencimento</th><th>Pago em</th><th class="dr-n">Valor lançado</th><th class="dr-n">Valor pago</th><th class="dr-n">Acréscimo</th><th>Situação</th><th>Extrato</th></tr></thead>
        <tbody>${g.l.map(linha).join('')}</tbody></table></div>`).join('')
        : `<div class="fc-sub" style="padding:18px 4px">${L.length ? 'Nenhum DARE pago com esses filtros.' : `Nenhum DARE pago em ${e(mesTxt(P.mes))} nas empresas consultadas.`}</div>`}
      <div class="fc-sub dr-pasta">Última consulta dos pagos de ${e(mesTxt(P.mes))}: ${e(quando)}${meta.por ? ' · ' + e(meta.por) : ''} · “Pago em” é a Data Atual. e “Valor pago” é o Valor Atualizado do Conta Corrente. O número copiado é o Nr. Lançamento.<br>Consulta automática dos pagos todos os dias: 08:15 · 10:15 · 12:30 · 14:30 · 16:15 · 18:00 (mês atual e, até o 10º dia útil, também o mês anterior).</div>`}`;
    ligarPagos(L, vis);
  }

  function ligarPagos(L, vis) {
    const P = R.pg;
    ligaAbas();
    const por = new Map(L.map((x) => [chPg(x), x]));
    $('#dpMes').onchange = (ev) => { P.mes = ev.target.value; P.d = null; carregarPagos(); };
    $('#dpEmp').onchange = (ev) => { P.emp = ev.target.value; desenharPagos(); };
    $('#dpRec').onchange = (ev) => { P.rec = ev.target.value; desenharPagos(); };
    $('#dpSit').onchange = (ev) => { P.sit = ev.target.value; desenharPagos(); };
    const bu = $('#dpBusca');
    let t; bu.oninput = () => { clearTimeout(t); t = setTimeout(() => { P.busca = bu.value.trim(); desenharPagos(); const n = $('#dpBusca'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 250); };
    $('#dpLer').onclick = atualizarPagos;
    const copia = async (lista, msg) => {
      if (!lista.length) return;
      try { await navigator.clipboard.writeText(lista.map((x) => x.nr).join('\n')); } catch (_) { toast('Não consegui copiar para a área de transferência.', true); return; }
      lista.forEach((x) => P.cop.add(chPg(x)));
      toast(msg);
    };
    document.querySelectorAll('#drRaiz [data-cp]').forEach((b) => b.onclick = async () => {
      const x = por.get(b.dataset.cp); if (!x) return;
      try { await navigator.clipboard.writeText(x.nr); } catch (_) { toast('Não consegui copiar para a área de transferência.', true); return; }
      P.cop.add(b.dataset.cp); b.classList.add('ok'); b.textContent = '✓ copiado';
    });
    $('#dpCopTodos').onclick = () => copia(vis, `${vis.length} número${vis.length === 1 ? '' : 's'} de DARE copiado${vis.length === 1 ? '' : 's'} (um por linha).`).then(desenharPagos);
    document.querySelectorAll('#drRaiz [data-cpemp]').forEach((b) => b.onclick = () => {
      const l = vis.filter((x) => x.ie === b.dataset.cpemp);
      copia(l, `${l.length} número${l.length === 1 ? '' : 's'} de DARE copiado${l.length === 1 ? '' : 's'} (um por linha).`).then(desenharPagos);
    });
    document.querySelectorAll('#drRaiz [data-pext]').forEach((b) => b.onclick = () => extratoPago(por.get(b.dataset.pext)));
    document.querySelectorAll('#drRaiz [data-dom]').forEach((b) => b.onclick = () => domAbrir(L.filter((x) => x.ie === b.dataset.dom && eh1658(x))));
    document.querySelectorAll('#drRaiz [data-abrir]').forEach((a) => a.onclick = async (ev) => { ev.preventDefault(); const r = await window.fiscocont.dare.abrir(a.dataset.abrir); if (r && r.error) toast(r.error, true); });
  }

  // ------------------------------------------------------------------ ICMS Antecipado (1658) → Domínio Escrita Fiscal
  // O sistema digita no Domínio (tela Outros Lançamentos · Lançados Estaduais) cada DARE 1658 pago no período:
  // Data = pago em · Ajuste 41 · Valor = valor lançado · Observação "DARE ICMS Antecipado n. <nº>" · Ajuste no SPED RO020003 ·
  // Complementar: Número Guia - DAR = nº do DARE e Código de receita 1658 · Gravar. Confere a tela antes de gravar cada um.
  const eh1658 = (x) => /^\s*1658\b/.test(String(x.rec || ''));
  const MESAB = ['JAN', 'FEV', 'MAR', 'ABR', 'MAI', 'JUN', 'JUL', 'AGO', 'SET', 'OUT', 'NOV', 'DEZ'];
  const chDom = (x) => `${String(x.nr).replace(/\D/g, '')}_${x.parc || '00'}`;
  let _domDesliga = null;
  async function domAbrir(lista, msg, ign) {
    if (!lista.length) return;
    const x0 = lista[0], P = R.pg, comp = `${MESAB[+P.mes.slice(4) - 1]}/${P.mes.slice(0, 4)}`;
    const r = await window.fiscocont.dare.domLancados(x0.ie);
    if (r && r.error) { toast(r.error, true); return; }
    const lanc = r.lancados || {};
    lista = [...lista].sort((a, b) => (dt(a.pagoEm) || 0) - (dt(b.pagoEm) || 0) || a.nr.localeCompare(b.nr));
    const fmtV = (v) => (Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const quando = (iso) => (iso ? new Date(iso).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '');
    const st = (x) => {
      const l = lanc[chDom(x)];
      if (!l) return `<span class="dp-st ed">a lançar</span> <a href="#" data-dja="${e(chDom(x))}" title="Lançado à mão no Domínio: marca para o sistema não lançar de novo">já está no Domínio</a>`;
      if (l.duvida) return `<span class="dp-st at">conferir no Domínio</span><small class="dp-pr">o Gravar foi feito em ${e(quando(l.em))}, mas a tela não confirmou</small> <a href="#" data-dlib="${e(chDom(x))}">não foi gravado, liberar</a>`;
      return `<span class="dp-st pc">${l.manual ? 'já estava no Domínio' : 'lançado'}</span><small class="dp-pr">${l.manual ? 'marcado' : 'gravado'} em ${e(quando(l.em))}${l.por ? ' · ' + e(l.por) : ''}</small> <a href="#" data-dlib="${e(chDom(x))}">desmarcar</a>`;
    };
    const pend = lista.filter((x) => !lanc[chDom(x)]);
    const m = usrModal(`
      <div class="dif-k">Débitos e DARE · Domínio Escrita Fiscal</div>
      <h3 style="margin:6px 0 2px">Lançar ICMS Antecipado no Domínio</h3>
      <div class="dif-sub">${e(x0.razao || x0.nome)} · IE ${e(x0.ie)} · competência <b>${e(comp)}</b> · DAREs de receita 1658 pagos em ${e(mesTxt(P.mes))}</div>
      ${msg ? `<div class="fc-aviso" style="margin:12px 0 0">${msg}</div>` : ''}
      <table class="fc-tab dp-tab" style="margin-top:12px"><thead><tr><th></th><th>DARE</th><th>Pago em</th><th class="dr-n">Valor lançado</th><th>Situação</th></tr></thead><tbody>
      ${lista.map((x) => `<tr><td><input type="checkbox" data-dsel="${e(chDom(x))}" ${lanc[chDom(x)] ? 'disabled' : 'checked'}></td><td><b>${e(x.nr)}</b><small>parc. ${e(x.parc || '00')}</small></td>
        <td>${e(x.pagoEm)}</td><td class="dr-n">${fmtV(x.valorN)}</td><td>${st(x)}</td></tr>`).join('')}
      </tbody></table>
      <div class="dom-pass"><b>Antes de começar, no Domínio:</b>
        <ol><li>Abra a empresa <b>${e(x0.razao || x0.nome)}</b> na competência <b>${e(comp)}</b>.</li>
        <li>Abra <b>Movimentos › Outros › Impostos Lançados › Estadual</b> e deixe a tela aberta, sem registro em edição.</li>
        <li>Enquanto o sistema digita, não use o mouse nem o teclado. <b>Para parar, clique em qualquer outra janela.</b></li></ol>
        <small>Para cada DARE: Data = pago em · Ajuste 41 · Valor = valor lançado · Observação “DARE ICMS Antecipado n. nº” · Ajuste no SPED RO020003 ·
        aba Complementar: Número Guia - DAR = nº do DARE e Código de receita 1658 · Gravar. O sistema lê a tela e confere tudo antes de gravar; se algo não bater, cancela o registro e para.</small></div>
      <div class="fc-prog" id="domProg" hidden><i></i><span></span></div>
      <div class="dif-acts" style="margin-top:14px">
        <button class="act inv-export" id="domFechar">Fechar</button>
        <button class="act inv-export" id="domTeste" title="Preenche o primeiro DARE marcado, confere e cancela (não grava)">Testar sem gravar</button>
        <button class="act inv-export" id="domGo" style="background:var(--accent);color:#fff;border-color:transparent">Lançar e gravar <b id="domN">${pend.length}</b></button>
      </div>`);
    const sel = () => lista.filter((x) => { const c = m.querySelector(`[data-dsel="${CSS.escape(chDom(x))}"]`); return c && c.checked && !c.disabled; });
    const conta = () => { const n = sel().length; m.querySelector('#domN').textContent = n; m.querySelector('#domGo').disabled = !n; m.querySelector('#domTeste').disabled = !n; };
    m.querySelectorAll('[data-dsel]').forEach((c) => c.onchange = conta);
    conta();
    m.querySelector('#domFechar').onclick = () => { m.hidden = true; };
    m.querySelectorAll('[data-dlib]').forEach((a) => a.onclick = async (ev) => {
      ev.preventDefault();
      const q = await window.fiscocont.dare.domDesmarcar({ ie: x0.ie, k: a.dataset.dlib });
      if (q && q.error) { toast(q.error, true); return; }
      domAbrir(lista);
    });
    m.querySelectorAll('[data-dja]').forEach((a) => a.onclick = async (ev) => {
      ev.preventDefault();
      const x = lista.find((y) => chDom(y) === a.dataset.dja); if (!x) return;
      const q = await window.fiscocont.dare.domMarcar({ ie: x0.ie, k: chDom(x), mes: P.mes, data: x.pagoEm, valor: x.valorN });
      if (q && q.error) { toast(q.error, true); return; }
      domAbrir(lista);
    });
    const vai = async (teste, ignorarEmpresa) => {
      const itens = sel();
      if (!itens.length) return;
      m.querySelectorAll('button, input').forEach((b) => { b.disabled = true; });
      const pg = m.querySelector('#domProg'); pg.hidden = false;
      const txt = (t) => { pg.querySelector('span').textContent = t; };
      txt('Abrindo o Domínio e conferindo a tela…');
      if (_domDesliga) _domDesliga();
      _domDesliga = window.fiscocont.dare.onDomProg((ev) => {
        if (ev.tipo === 'item') txt(`${teste ? 'Testando' : 'Lançando'} ${ev.i} de ${teste ? 1 : itens.length} · DARE ${ev.nr}…`);
        else if (ev.tipo === 'gravado') txt(`DARE ${ev.nr} gravado no Domínio.`);
      });
      const q = await window.fiscocont.dare.domLancar({ ie: x0.ie, mes: P.mes, empresa: x0.razao || x0.nome, teste, ignorarEmpresa,
        itens: (teste ? itens.slice(0, 1) : itens).map((x) => ({ nr: x.nr, parc: x.parc || '00', pagoEm: x.pagoEm, valorN: x.valorN })) });
      if (_domDesliga) { _domDesliga(); _domDesliga = null; }
      if (q && q.error) { domAbrir(lista, e(q.error)); return; }
      const nG = (q.gravados || []).length;
      if (q.motivo === 'empresa') {
        domAbrir(lista, `O sistema não encontrou “${e(x0.razao || x0.nome)}” na tela do Domínio. Confira a empresa aberta no Domínio.
          <div style="margin-top:8px"><button class="fc-b" id="domIgn">A empresa aberta no Domínio está certa, continuar</button></div>`, { teste });
        return;
      }
      let aviso = '';
      if (teste && q.conferido) aviso = '✓ Teste concluído: o sistema preencheu o primeiro DARE, conferiu as duas abas e cancelou o registro (nada foi gravado). Pode lançar e gravar.';
      else if (q.erro) aviso = `${nG ? `${nG} DARE(s) gravado(s). ` : ''}O lançamento parou: ${e(q.erro)}${q.tela ? `<details style="margin-top:6px"><summary style="cursor:pointer">detalhes (o que o sistema viu)</summary><small style="white-space:pre-wrap;display:block;max-height:160px;overflow:auto">${e(q.tela)}</small></details>` : ''}`;
      else aviso = `✓ ${nG} DARE(s) gravado(s) no Domínio.`;
      if ((q.duvida || []).length) aviso += ` Confira no Domínio o DARE ${e(q.duvida.join(', '))}: o Gravar foi feito, mas a tela não confirmou.`;
      if ((q.falhaMarca || []).length) aviso += ' (A marcação na nuvem falhou para alguns DAREs; ficou só neste computador.)';
      toast(q.erro ? 'O lançamento no Domínio parou.' : teste ? 'Teste no Domínio concluído.' : `${nG} DARE(s) lançado(s) no Domínio.`, !!q.erro);
      domAbrir(lista, aviso);
    };
    // a pessoa confirmou que a empresa aberta no Domínio está certa (o nome lá pode ser diferente do cadastro na SEFIN)
    if (ign && m.querySelector('#domIgn')) m.querySelector('#domIgn').onclick = () => vai(ign.teste, true);
    m.querySelector('#domTeste').onclick = () => vai(true, false);
    m.querySelector('#domGo').onclick = () => vai(false, false);
  }

  async function atualizarPagos() {
    if (R.semCert) return;
    const P = R.pg, btn = $('#dpLer'); btn.disabled = true;
    R.consultando = true; R.progTxt = 'Entrando no portal da SEFIN…';
    const prog = $('#drProg'); if (prog) { prog.hidden = false; prog.querySelector('span').textContent = R.progTxt; }
    const r = await window.fiscocont.dare.lerPagos(P.mes, P.emp ? { ie: P.emp } : {});
    R.consultando = false; R.progTxt = '';
    const p2 = $('#drProg'); if (p2) p2.hidden = true;
    if (r && r.error) { if (R.aba === 'pagos' && R.pg.d) desenharPagos(); toast(r.error, true); return; }
    toast(P.emp ? `Pagos atualizados: ${r.qtd} lançamento(s) pago(s) em ${mesTxt(P.mes)}.`
      : `Consulta concluída: ${r.qtd} DARE(s) pago(s) em ${r.comPago} empresa(s) · ${brl(r.total)}${r.falhas ? ` · ${r.falhas} sem resposta` : ''}.`);
    if (R.aba === 'pagos') carregarPagos();
  }

  async function extratoPago(x) {
    if (!x || R.semCert) return;
    const prog = $('#drProg'); if (prog) { prog.hidden = false; prog.querySelector('span').textContent = 'Baixando o extrato…'; }
    const r = await window.fiscocont.dare.extratoPago({ ie: x.ie, nome: x.nome, razao: x.razao, cnpj: x.cnpj, venc: x.venc, nr: x.nr, parc: x.parc || '00', rec: x.rec, mes: x.mes });
    if (prog) prog.hidden = true;
    if (r && r.error) { toast(r.error, true); return; }
    toast('Extrato salvo na pasta da empresa.');
    window.fiscocont.dare.abrir(r.arquivo);
    if (R.aba === 'pagos') carregarPagos();
  }

  // ------------------------------------------------------------------ PDF do painel (filtros da tela)
  async function exportar() {
    const L = linhas().filter(passa);
    const porE = new Map();
    L.forEach((x) => { if (!porE.has(x.ie)) porE.set(x.ie, { nome: x.nome, ie: x.ie, cnpj: x.cnpj, qd: x.qd, l: [] }); porE.get(x.ie).l.push(x); });
    const tot = L.reduce((s, x) => s + (x.valorN || 0), 0), venc = L.filter((x) => x.dias < 0);
    const html = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><style>*{box-sizing:border-box}body{margin:0;font-family:'Segoe UI',Arial,sans-serif;color:#141b2d;padding:6px 4px}
      .hd{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid #1d4ed8;padding-bottom:10px;margin-bottom:14px}.tag{font-size:10px;font-weight:800;letter-spacing:.08em;color:#1d4ed8}
      h1{margin:4px 0 2px;font-size:20px}.sub{color:#5a6785;font-size:11.5px}.esc{text-align:right;font-size:11px;color:#5a6785}.esc b{display:block;font-size:13px;color:#1f2a5a}
      .k{display:flex;gap:10px;margin-bottom:12px}.k div{flex:1;border:1px solid #e5e9f1;border-top:4px solid var(--c);border-radius:10px;padding:8px 12px}.k b{display:block;font-size:18px;color:var(--c)}.k span{font-size:11px;color:#5a6785}
      h3{margin:12px 0 2px;font-size:13px;break-after:avoid}small{color:#5a6785;font-size:10.5px;display:block;break-after:avoid}
      table{width:100%;border-collapse:collapse;font-size:10.8px;margin-top:4px}th{text-align:left;font-size:9.5px;color:#8a93ad;text-transform:uppercase;padding:5px;border-bottom:1.5px solid #e5e9f1}
      td{padding:5px;border-bottom:1px solid #eef0f6}tr{break-inside:avoid}thead{display:table-header-group}.n{text-align:right}.v{color:#b91c1c;font-weight:700}</style></head><body>
      <div class="hd"><div><div class="tag">SEFIN-RO · PORTAL DO CONTRIBUINTE</div><h1>Débitos em aberto · exercício ${e(R.ano)}</h1><div class="sub">${porE.size} empresa(s) · posição de ${e(R.d.meta ? new Date(R.d.meta.ultimaLeitura).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '')}</div></div>
      <div class="esc"><b>Liddera | Inteligência em Negócios</b>Gerado pelo FiscoCont+ em ${qdo(new Date().toISOString())}</div></div>
      <div class="k"><div style="--c:#1d4ed8"><b>${brl(tot)}</b><span>Total em aberto · ${L.length} débito(s)</span></div><div style="--c:#dc2626"><b>${brl(venc.reduce((s, x) => s + x.valorN, 0))}</b><span>Vencidos · ${venc.length}</span></div></div>
      ${[...porE.values()].map((g) => `<h3>${e(g.nome)}</h3><small>IE ${e(g.ie)}${g.cnpj ? ' · CNPJ ' + fmtCnpj(g.cnpj) : ''} · ${brl(g.l.reduce((s, x) => s + x.valorN, 0))}${g.qd ? ' · consultado no portal em ' + qdo(g.qd) : ''}</small>
        <table><thead><tr><th>Lançamento</th><th>Parc.</th><th>Referência</th><th>Receita</th><th>Vencimento</th><th class="n">Valor</th><th>Situação</th></tr></thead><tbody>
        ${g.l.map((x) => `<tr><td>${e(x.nr)}</td><td>${e(x.parc)}</td><td>${e(x.ref)}</td><td>${e(x.rec)}</td><td>${e(x.venc)}</td><td class="n">${brl(x.valorN)}</td><td class="${x.dias < 0 ? 'v' : ''}">${sit(x)[0]}</td></tr>`).join('')}</tbody></table>`).join('')}
      </body></html>`;
    const nome = `Débitos SEFIN-RO ${R.ano}${R.emp ? ' - ' + ((L[0] || {}).nome || '') : ''} - ${new Date().toLocaleDateString('pt-BR').replace(/\//g, '-')}`;
    const r = await window.fiscocont.dare.exportar(html, nome);
    if (r && r.error) toast(r.error, true); else if (r && r.ok) toast('PDF salvo.');
  }

  // cartão do menu: quantos débitos vencem nos próximos 7 dias (hoje incluído); pulsa quando há vencido
  async function badge() {
    const el = document.getElementById('dareCnt'), rs = document.getElementById('dareResumo'); if (!el) return;
    const nav = el.closest('.nav-item');
    if (nav && nav.classList.contains('role-hidden')) { el.hidden = true; return; }
    const r = await window.fiscocont.dare.resumo(String(new Date().getFullYear())).catch(() => null);
    if (!r || r.error || !Array.isArray(r.vencs)) { el.hidden = true; if (rs) rs.textContent = 'Débitos da SEFIN'; return; }
    const h = hoje0();
    let sete = 0, vencN = 0, vencV = 0;
    r.vencs.forEach((x) => { const d = dt(x.v); if (!d) return; const n = Math.round((d - h) / 864e5); if (n >= 0 && n <= 7) sete++; else if (n < 0) { vencN++; vencV += x.x || 0; } });
    el.textContent = sete.toLocaleString('pt-BR'); el.hidden = !sete;
    el.classList.toggle('nova', vencN > 0);
    el.title = `${sete} vencem em 7 dias${vencN ? ` · ${vencN} vencido(s)` : ''}`;
    if (rs) rs.textContent = sete ? `${sete} vence${sete === 1 ? '' : 'm'} em 7 dias` : vencN ? `${vencN} vencido${vencN === 1 ? '' : 's'}` : 'Nenhum vencimento próximo';
  }
  window._dareBadge = badge;

  // ------------------------------------------------------------------ consulta automática: avisa a equipe da novidade
  // Fisconforme 4x e DAREs (em aberto e pagos) 6x por dia, no primeiro FiscoCont+ aberto com o e-CPF do contador (electron/agenda_sefin.js).
  // Aqui, em qualquer computador, o sistema confere de tempos em tempos se houve leitura nova e mostra o aviso.
  const VISTO = 'fc_sefin_visto';
  const lerVisto = () => { try { return JSON.parse(localStorage.getItem(VISTO) || '{}'); } catch (_) { return {}; } };
  const gravaVisto = (v) => { try { localStorage.setItem(VISTO, JSON.stringify(v)); } catch (_) {} };
  function aviso(cls, titulo, linha, view) {
    let box = document.getElementById('sefinAvisos');
    if (!box) { box = document.createElement('div'); box.id = 'sefinAvisos'; box.className = 'sefin-avs'; document.body.appendChild(box); }
    const el = document.createElement('div');
    el.className = `sefin-av ${cls}`;
    el.innerHTML = `<b class="sa-ic">${cls === 'f' ? '<svg viewBox="0 0 24 24"><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.6 2H4.4z" fill="#fff"/></svg>' : ICONE}</b>
      <div><b>${e(titulo)}</b><span>${e(linha)}</span><em>Ver agora →</em></div><button title="Fechar">✕</button>`;
    el.querySelector('button').onclick = (ev) => { ev.stopPropagation(); el.remove(); };
    el.onclick = () => { const n = document.querySelector(`.nav-item[data-view="${view}"]`); if (n) n.click(); el.remove(); };
    box.appendChild(el);
    setTimeout(() => el.remove(), 20000);
  }
  async function vigia() {
    const v = lerVisto(), novo = { ...v };
    const nav = (view) => { const n = document.querySelector(`.nav-item[data-view="${view}"]`); return n && !n.classList.contains('role-hidden'); };
    if (nav('fiscal-fisconforme') && window.fiscocont.fisconforme.resumo) {
      const r = await window.fiscocont.fisconforme.resumo().catch(() => null);
      if (r && !r.error && r.ultimaLeitura) {
        if (v.f && v.f !== r.ultimaLeitura && r.novas > 0 && !r.primeira) {
          aviso('f', `Fisconforme: ${r.novas} notificaç${r.novas === 1 ? 'ão nova' : 'ões novas'}`,
            (r.novasEmp || []).map((x) => `${x.nome} (${x.n})`).join(' · ') || 'Veja no Fisconforme', 'fiscal-fisconforme');
        }
        novo.f = r.ultimaLeitura;
        if (window._fiscBadge) window._fiscBadge();
      }
    }
    if (nav('fiscal-dare')) {
      const r = await window.fiscocont.dare.resumo(String(new Date().getFullYear())).catch(() => null);
      if (r && !r.error && r.ultimaLeitura) {
        if (v.d && v.d !== r.ultimaLeitura && r.novos > 0) {
          aviso('d', `Débitos e DARE: ${r.novos} débito${r.novos === 1 ? ' novo' : 's novos'}`,
            `${brl(r.novosValor)}${(r.novosEmp || []).length ? ' · ' + r.novosEmp.map((x) => `${x.nome} (${x.n})`).join(' · ') : ''}`, 'fiscal-dare');
        }
        novo.d = r.ultimaLeitura;
        badge();
      }
    }
    gravaVisto(novo);
  }
  setInterval(() => { vigia().catch(() => {}); }, 3 * 60 * 1000);
  setTimeout(() => { vigia().catch(() => {}); }, 15000);
  if (window.fiscocont.sefin) window.fiscocont.sefin.onAuto(() => { setTimeout(() => { vigia().catch(() => {}); if ($('#drRaiz') && !$('#view-fiscal-dare').hidden) carregar(); }, 1500); });

  window._dareEntrar = entrar;
})();
