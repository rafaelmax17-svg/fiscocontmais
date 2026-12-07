'use strict';
// Fisconforme · SEFIN-RO — painel das notificações de todas as empresas (equipe; janela da consulta e portal só para o Admin). A tela não fala em "robô": o texto é sempre "o sistema"..
// Ao entrar, confere se o e-CPF do contador está instalado no Windows ANTES de qualquer leitura.
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ST = { pendente: ['Pendente', 'pe'], contestado: ['Contestada', 'co'], indeferido: ['Indeferida', 'in'], resolvido: ['Resolvida', 'ok'], fora: ['Saiu das listas', 'fo'] };
  const F = { est: null, d: null, filtro: 'pendente', emp: '', malha: '', busca: '', aberto: '', mostrar: 120,
    sel: new Set(), lote: null, pasta: '', lendo: false };      // lote: { st: Map(codigo → {st, arquivo, msg}), i, n, nome }
  const fmtCnpj = (c) => String(c || '').replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5');
  const fmtCpf = (c) => String(c || '').replace(/^(\d{3})(\d{3})(\d{3})(\d{2})$/, '$1.$2.$3-$4');
  const per = (p) => /^\d{6}$/.test(p || '') ? `${p.slice(4)}/${p.slice(0, 4)}` : (p || '');
  const dBr = (iso) => iso ? iso.slice(0, 10).split('-').reverse().join('/') : '';
  const dias = (iso) => iso ? Math.max(0, Math.round((Date.now() - new Date(iso.slice(0, 10) + 'T12:00:00')) / 864e5)) : 0;
  let desliga = null;
  const LOGO = '<div class="fc-logo"><img src="img/fisconforme-logo.png" alt="Fisconforme"></div>';
  const ehAdm = () => typeof ROLE !== 'undefined' && ROLE === 'admin';

  async function entrar() {
    const raiz = $('#fcRaiz');
    raiz.innerHTML = '<div class="lic-empty">Conferindo o certificado do contador…</div>';
    const est = await window.fiscocont.fisconforme.estado();
    if (est && est.error) { raiz.innerHTML = `<div class="lic-empty">${e(est.error)}</div>`; return; }
    F.est = est; F.semCert = false;
    if (!est.certs.length) {
      // sem o e-CPF neste computador: não consulta nada no portal, mas mostra a última leitura salva (se houver)
      const d = await window.fiscocont.fisconforme.dados();
      if (d && !d.error && d.meta) { F.semCert = true; F.d = d; F.anim = true; desenhar(); return; }
      semCertificado(); return;
    }
    if (!est.escolhido) { semCertificado(); return; }
    if (!desliga) {
      desliga = window.fiscocont.fisconforme.onProgresso((p) => {
        F.progTxt = p.fim ? '' : (p.txt || '');
        const el = $('#fcProg'); if (!el || F.lote) return;
        el.hidden = !!p.fim; el.querySelector('span').textContent = p.txt || '';
      });
      window.fiscocont.fisconforme.onLote(eventoLote);
      let tp = null;     // leitura: a tela se atualiza a cada página gravada
      window.fiscocont.fisconforme.onParcial(() => { clearTimeout(tp); tp = setTimeout(() => carregar(true), 1200); });
    }
    try { const pl = await window.fiscocont.fisconforme.pastaLote(); F.pasta = (pl && pl.pasta) || ''; } catch (_) {}
    await carregar();
  }

  // ------------------------------------------------------------------ sem certificado: avisa antes de qualquer coisa
  function semCertificado() {
    const est = F.est;
    $('#fcRaiz').innerHTML = `<div class="fc-hd"><div class="fc-tit">${LOGO}<div><span class="fc-tag">SEFIN-RO · FISCONFORME</span><h2>Notificações do Fisconforme</h2></div></div></div>
      <div class="fc-alerta"><b>${est.certs.length ? 'Escolha o certificado do contador' : 'Certificado do contador não encontrado neste computador'}</b>
      ${est.certs.length
        ? `<p>Há mais de um e-CPF instalado no Windows. Escolha o do contador que acessa o Fisconforme:</p>
           <div class="fc-certs">${est.certs.map((c) => `<button class="fc-cert" data-cpf="${e(c.cpf)}"><b>${e(c.nome)}</b><small>CPF ${fmtCpf(c.cpf)} · vence ${dBr(c.vence)}${c.vencido ? ' · <em>vencido</em>' : ''}</small></button>`).join('')}</div>`
        : `<p>O sistema consulta o portal da SEFIN com o <b>e-CPF do contador</b> instalado no Windows (certificado A1). Nenhum e-CPF foi encontrado aqui${est.aviso ? ` (${e(est.aviso)})` : ''}.</p>
           <p>Instale o certificado neste computador (duplo clique no arquivo .pfx → “Usuário atual”) e abra o módulo de novo. Nada foi consultado.</p>`}
      <button class="act inv-export" id="fcRever">Conferir de novo</button></div>`;
    $('#fcRever').onclick = entrar;
    document.querySelectorAll('.fc-cert').forEach((b) => b.onclick = async () => {
      const c = F.est.certs.find((x) => x.cpf === b.dataset.cpf);
      if (c && c.vencido) { toast('Esse certificado está vencido.', true); return; }
      await window.fiscocont.fisconforme.escolherCert(b.dataset.cpf); entrar();
    });
  }

  async function carregar(quieto) {
    const d = await window.fiscocont.fisconforme.dados();
    if (d && d.error) { if (!quieto) toast(d.error, true); return; }
    F.d = d; F.anim = !quieto; desenhar(); badge();
  }

  // ------------------------------------------------------------------ baixa em lote (21/11/2026)
  const ST_L = { rodando: ['run', '⏳ Baixando…'], ok: ['ok', '✓ Baixada'], erro: ['er', '✕ Não baixou'], fila: ['fila', 'na fila'], pulada: ['fila', 'ficou de fora'], cancelada: ['fila', 'cancelada'] };
  const celLote = (cod) => {
    const x = F.lote && F.lote.st.get(cod);
    if (!x) return '';
    const [c, rot] = ST_L[x.st] || ST_L.fila;
    return `<span class="fc-lt ${c}">${rot}</span>${x.arquivo ? `<small class="fc-la">${e(x.arquivo)}</small>` : ''}${x.msg && x.st !== 'ok' ? `<small class="fc-la er">${e(x.msg)}</small>` : ''}`;
  };
  function barraLote() {
    const L = F.lote, n = F.sel.size;
    if (!L && !n) return '';
    if (L && L.rodando) {
      const pct = L.n ? Math.round(((L.i || 1) - 1) / L.n * 100) : 0;
      return `<div class="fc-lote on"><div class="fc-lp"><b>Baixando ${L.i || 1} de ${L.n}</b>${L.nome ? ` · ${e(L.nome)}` : ''}<span>uma única entrada no portal · a tela atualiza a cada notificação</span>
        <div class="fc-tr"><i style="width:${pct}%"></i></div></div><button class="fc-b" id="fcLoteParar">Parar</button></div>`;
    }
    return `<div class="fc-lote"><b>${n} selecionada${n === 1 ? '' : 's'}</b>
      <button class="fc-b" id="fcSelPend">Selecionar todas as pendentes</button>${n ? '<button class="fc-b" id="fcSelLimpa">Limpar</button>' : ''}
      <button class="fc-b fc-bp" id="fcLoteIr"${!n || F.semCert ? ' disabled' : ''}${F.semCert ? ' title="Precisa do e-CPF do contador instalado neste computador"' : ''}>⬇ Baixar ${n || ''} notificaç${n === 1 ? 'ão' : 'ões'}</button>
      <span class="fc-pasta">📁 ${F.pasta ? `Salvar em: <b title="${e(F.pasta)}">${e(F.pasta)}</b>` : 'Pasta ainda não escolhida neste computador'}
        <button class="fc-lk" id="fcPastaTroca">${F.pasta ? 'trocar' : 'escolher'}</button>${F.pasta ? '<button class="fc-lk" id="fcPastaAbre">abrir</button>' : ''}</span></div>`;
  }
  function eventoLote(x) {
    if (!F.lote) return;
    if (x.fim) { F.lote.rodando = false; fimLote(); return; }
    F.lote.st.set(x.codigo, { st: x.st, arquivo: x.arquivo || '', msg: x.msg || '' });
    if (x.st === 'rodando') { F.lote.i = x.i; F.lote.n = x.n; F.lote.nome = x.nome; }
    if (x.st === 'ok') F.lote.ok++; if (x.st === 'erro') F.lote.erro++;
    const c = document.getElementById(`fcL${x.codigo}`); if (c) c.innerHTML = celLote(x.codigo);
    const b = document.getElementById('fcLoteBox'); if (b) { b.innerHTML = barraLote(); ligarLote(); }
  }
  async function fimLote() {
    const L = F.lote;
    toast(`${L.ok} notificaç${L.ok === 1 ? 'ão baixada' : 'ões baixadas'}${L.erro ? ` · ${L.erro} com problema (veja na lista)` : ''}.`, !!L.erro && !L.ok);
    F.sel.clear();
    await carregar(true);
  }
  async function escolherPasta() {
    const r = await window.fiscocont.fisconforme.escolherPastaLote();
    if (r && r.error) { toast(r.error, true); return false; }
    F.pasta = (r && r.pasta) || F.pasta;
    const b = document.getElementById('fcLoteBox'); if (b) { b.innerHTML = barraLote(); ligarLote(); }
    return !!F.pasta;
  }
  function perguntaCiencia(nv, vistas) {
    return new Promise((ok) => {
      const m = document.createElement('div'); m.className = 'fc-modal';
      m.innerHTML = `<div class="fc-mc"><h3>Baixar ${nv + vistas} notificaç${nv + vistas === 1 ? 'ão' : 'ões'}?</h3>
        <p class="fc-sub">${vistas ? `${vistas} já ${vistas === 1 ? 'foi visualizada e baixa' : 'foram visualizadas e baixam'} direto.<br>` : ''}
        <b class="fc-warn">${nv} ainda não ${nv === 1 ? 'foi visualizada' : 'foram visualizadas'}: ao baixar, a SEFIN registra a ciência e começa o prazo de cada uma (Decreto 23.856/2019, art. 3º, § 3º).</b></p>
        <div class="fc-mb"><button class="fc-b" data-r="">Cancelar</button>${vistas ? `<button class="fc-b" data-r="vistas">Só as já visualizadas (${vistas})</button>` : ''}<button class="fc-b fc-bp" data-r="todas">Baixar ${nv + vistas === 1 ? 'e dar ciência' : `as ${nv + vistas}`}</button></div></div>`;
      m.querySelectorAll('[data-r]').forEach((b) => b.onclick = () => { m.remove(); ok(b.dataset.r); });
      document.body.appendChild(m);
    });
  }
  async function baixarLote() {
    if (!F.sel.size) return;
    if (!F.pasta && !(await escolherPasta())) return;
    const ns = [...F.sel].map((c) => F.d.notif.find((x) => x.codigo === c)).filter(Boolean);
    const nv = ns.filter((n) => !n.detalhe).length;
    let comCiencia = false, cods = ns.map((n) => n.codigo);
    if (nv) {
      const r = await perguntaCiencia(nv, ns.length - nv);
      if (!r) return;
      if (r === 'vistas') cods = ns.filter((n) => n.detalhe).map((n) => n.codigo); else comCiencia = true;
    }
    if (!cods.length) return;
    F.lote = { rodando: true, st: new Map(cods.map((c) => [c, { st: 'fila' }])), i: 0, n: cods.length, nome: '', ok: 0, erro: 0 };
    desenhar();
    const r = await window.fiscocont.fisconforme.baixarLote(cods, comCiencia);
    if (r && r.error) { toast(r.error, true); F.lote.rodando = false; desenhar(); }
  }
  function ligarLote() {
    const g = (id) => document.getElementById(id);
    if (g('fcSelPend')) g('fcSelPend').onclick = () => { F.d.notif.filter((n) => n.status === 'pendente').forEach((n) => F.sel.add(n.codigo)); desenhar(); };
    if (g('fcSelLimpa')) g('fcSelLimpa').onclick = () => { F.sel.clear(); desenhar(); };
    if (g('fcLoteIr')) g('fcLoteIr').onclick = baixarLote;
    if (g('fcPastaTroca')) g('fcPastaTroca').onclick = escolherPasta;
    if (g('fcPastaAbre')) g('fcPastaAbre').onclick = async () => { const x = await window.fiscocont.fisconforme.abrirPastaLote(); if (x && x.error) toast(x.error, true); };
    if (g('fcLoteParar')) g('fcLoteParar').onclick = async (ev) => { ev.target.disabled = true; ev.target.textContent = 'Parando…'; await window.fiscocont.fisconforme.pararLote(); };
  }

  // contador no ícone do menu: quantidade exata de pendentes da última leitura; pulsa quando a última leitura trouxe notificação nova
  async function badge() {
    const el = document.getElementById('fiscCnt'); if (!el) return;
    const nav = el.closest('.nav-item');
    if (nav && nav.classList.contains('role-hidden')) { el.hidden = true; return; }
    const r = await window.fiscocont.fisconforme.resumo().catch(() => null);
    const rs = document.getElementById('fiscResumo');
    if (!r || r.error || r.pendentes == null) { el.hidden = true; return; }
    el.textContent = r.pendentes.toLocaleString('pt-BR');   // quantidade exata, sem abreviar
    el.hidden = !r.pendentes;
    if (rs) rs.textContent = r.pendentes ? `${r.pendentes.toLocaleString('pt-BR')} pendente${r.pendentes === 1 ? '' : 's'}${r.novas && !r.primeira ? ` · ${r.novas} nova${r.novas === 1 ? '' : 's'}` : ''}` : 'Nenhuma pendente';
    el.classList.toggle('nova', !!r.novas && !r.primeira);
    el.title = `${r.pendentes} pendente(s)${r.novas && !r.primeira ? ` · ${r.novas} nova(s) na última leitura` : ''}`;
  }
  window._fiscBadge = badge;
  // terminou a consulta automática: se a tela está aberta, mostra os dados novos
  if (window.fiscocont.sefin) window.fiscocont.sefin.onAuto(() => { setTimeout(() => { const v = document.getElementById('view-fiscal-fisconforme'); if (v && !v.hidden && F.d) carregar(); }, 1500); });

  function contar(notif, meta) {
    const c = { pendente: 0, contestado: 0, indeferido: 0, resolvido: 0, fora: 0, novas: 0, resMes: 0 };
    const mes = new Date().toISOString().slice(0, 7);
    const ult = meta ? meta.ultimaLeitura : '';
    const prim = meta ? meta.primeiraLeituraGeral : '';
    notif.forEach((n) => {
      c[n.status] = (c[n.status] || 0) + 1;
      if (ult && n.primeiraLeitura === ult && ult !== prim && n.status !== 'fora') c.novas++;
      if ((n.status === 'resolvido' || n.status === 'fora') && (n.statusDesde || '').slice(0, 7) === mes && n.primeiraVez !== n.statusDesde) c.resMes++;
    });
    return c;
  }
  const ehNova = (n) => F.d.meta && n.primeiraLeitura === F.d.meta.ultimaLeitura && F.d.meta.ultimaLeitura !== F.d.meta.primeiraLeituraGeral;

  // no fundo escuro do topo o vermelho-escuro some: usa um tom mais claro
  const corTopo = (c) => (c === '#be123c' ? '#e11d48' : c === '#fde68a' ? '#fcd34d' : c);   // topo claro: tons um pouco mais fortes

  // anel do topo: pendentes divididas pela idade
  function anel(fx, total) {
    const r = 78, C = 2 * Math.PI * r, t = fx.reduce((s, f) => s + f.n, 0) || 0;
    const usados = fx.filter((f) => f.n).length, gap = usados > 1 ? 3 : 0;
    let o = 0, h = '';
    if (t) fx.forEach((f, i) => {
      if (!f.n) return;
      const l = C * f.n / t;
      h += `<circle cx="95" cy="95" r="${r}" class="fh-rs" stroke="${corTopo(f.cor)}" stroke-dasharray="${Math.max(0.5, l - gap).toFixed(2)} ${C.toFixed(2)}" stroke-dashoffset="${(-o).toFixed(2)}" style="animation-delay:${(0.2 + i * 0.15).toFixed(2)}s"><title>${f.t}: ${f.n}</title></circle>`;
      o += l;
    });
    return `<svg viewBox="0 0 190 190" width="190" height="190" aria-label="${total} pendentes"><circle cx="95" cy="95" r="${r}" class="fh-rf"/><g transform="rotate(-90 95 95)">${h}</g></svg>`;
  }

  // gráfico de colunas (SVG) — cols: [{ r: rótulo, tt: dica, v: [valores] }]
  function colunas(cols, cores) {
    const W = 560, B = 120, n = Math.max(cols.length, 1), step = W / n, ns = (cols[0] && cols[0].v.length) || 1;
    const gw = Math.min(54, step * 0.72), bw = (gw - (ns - 1) * 3) / ns;
    const mxv = Math.max(1, ...cols.flatMap((c) => c.v));
    let h = `<line x1="0" y1="${B + 0.5}" x2="${W}" y2="${B + 0.5}" stroke="currentColor" stroke-opacity=".2"/>`;
    cols.forEach((c, i) => {
      const x0 = i * step + (step - gw) / 2;
      c.v.forEach((v, j) => {
        const hh = v / mxv * 92, x = x0 + j * (bw + 3);
        if (v) h += `<rect class="fh-bar" x="${x.toFixed(1)}" y="${(B - hh).toFixed(1)}" width="${bw.toFixed(1)}" height="${hh.toFixed(1)}" rx="4" fill="${cores[j]}" style="animation-delay:${(0.2 + i * 0.04).toFixed(2)}s"><title>${e(c.tt || c.r)}: ${v}</title></rect>
          <text x="${(x + bw / 2).toFixed(1)}" y="${(B - hh - 5).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="700" fill="currentColor" fill-opacity=".9">${v}</text>`;
      });
      h += `<text x="${(x0 + gw / 2).toFixed(1)}" y="${B + 17}" text-anchor="middle" font-size="11" fill="currentColor" fill-opacity=".75">${e(c.r)}</text>`;
    });
    return `<svg viewBox="0 0 ${W} 142" preserveAspectRatio="xMidYMid meet">${h}</svg>`;
  }

  const MES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  // gráfico do topo: "Evolução mês a mês" (apareceram × resolvidas, desde a primeira leitura do sistema)
  // ou "Por período" (pendentes pelo mês/ano de referência da notificação)
  function grafico(notif, meta, pend) {
    const _2 = (x) => String(x).padStart(2, '0');
    const prim = meta.primeiraLeituraGeral || '', ini = prim.slice(0, 7);
    const hoje = new Date(), meses = [];
    for (let k = 11; k >= 0; k--) { const x = new Date(hoje.getFullYear(), hoje.getMonth() - k, 1); const m = `${x.getFullYear()}-${_2(x.getMonth() + 1)}`; if (!ini || m >= ini) meses.push(m); }
    const ap = {}, rs = {}; let base = 0;
    notif.forEach((n) => {
      if (prim && n.primeiraLeitura === prim) base++; else { const m = (n.primeiraVez || '').slice(0, 7); ap[m] = (ap[m] || 0) + 1; }
      if ((n.status === 'resolvido' || n.status === 'fora') && n.statusDesde && n.primeiraVez !== n.statusDesde) { const m = n.statusDesde.slice(0, 7); rs[m] = (rs[m] || 0) + 1; }
    });
    const modo = F.graf || (meses.length >= 3 ? 'evol' : 'per');
    let corpo;
    if (modo === 'evol') {
      const cols = meses.map((m) => ({ r: MES[+m.slice(5) - 1], tt: `${MES[+m.slice(5) - 1]}/${m.slice(0, 4)}`, v: [ap[m] || 0, rs[m] || 0] }));
      const ini2 = ini ? `${MES[+ini.slice(5) - 1]}/${ini.slice(0, 4)}` : '';
      corpo = `<div class="fh-cl"><span><i style="background:#fb923c"></i>apareceram</span><span><i style="background:#10b981"></i>resolvidas</span></div>
        ${colunas(cols, ['#fb923c', '#10b981'])}
        <small class="fh-nt">Histórico desde ${e(ini2)}, quando o sistema fez a primeira leitura${base ? ` · as ${base} que já estavam no portal nessa leitura não entram em “apareceram”` : ''}.</small>`;
    } else {
      const pp = {}; pend.forEach((n) => { const p = /^\d{6}$/.test(n.periodo || '') ? n.periodo : '?'; pp[p] = (pp[p] || 0) + 1; });
      const ks = Object.keys(pp).filter((k) => k !== '?').sort();
      const ult = ks.slice(-12), ant = ks.slice(0, -12).reduce((s, k) => s + pp[k], 0) + (pp['?'] || 0);
      const cols = ult.map((k) => ({ r: `${MES[+k.slice(4) - 1]}/${k.slice(2, 4)}`, tt: per(k), v: [pp[k]] }));
      corpo = cols.length || ant ? `<div class="fh-cl"><span><i style="background:#fb923c"></i>pendentes do período</span></div>${colunas(cols, ['#fb923c'])}
        <small class="fh-nt">Mês/ano a que cada notificação pendente se refere${ant ? ` · mais <b>${ant}</b> de períodos anteriores${ult.length ? ` a ${per(ult[0])}` : ''}` : ''}.</small>` : '<small class="fh-nt">Nenhuma pendente.</small>';
    }
    return `<div class="fh-ch"><div class="fh-cht"><h4>${modo === 'evol' ? 'Evolução mês a mês' : 'Pendentes por período de referência'}</h4>
      <div class="fh-seg"><button data-g="evol"${modo === 'evol' ? ' class="on"' : ''}>Evolução</button><button data-g="per"${modo === 'per' ? ' class="on"' : ''}>Por período</button></div></div>${corpo}</div>`;
  }

  function desenhar() {
    const { notif, meta } = F.d;
    const est = F.est.escolhido || (meta && meta.contador) || { nome: 'contador', cpf: '' };
    const adm = ehAdm();
    const c = contar(notif, meta);
    const pend = notif.filter((n) => n.status === 'pendente');
    const empsPend = new Set(pend.map((n) => n.cnpj || n.nome)).size;
    // idade de cada pendente (desde que o sistema a encontrou pela primeira vez): 0 até 30 · 1 31–90 · 2 91–180 · 3 mais de 180 dias
    const idade = (n) => { const d = dias(n.primeiraVez); return d <= 30 ? 0 : d <= 90 ? 1 : d <= 180 ? 2 : 3; };
    const porMalha = {}; pend.forEach((n) => { (porMalha[n.desc] = porMalha[n.desc] || [0, 0, 0, 0])[idade(n)]++; });
    const soma = (v) => v.reduce((s, x) => s + x, 0);
    const malhasOrd = Object.entries(porMalha).map(([m, v]) => [m, soma(v), v]).sort((a, b) => b[1] - a[1]);
    const topM = malhasOrd.slice(0, 6), resto = malhasOrd.slice(6).reduce((s, x) => s + x[1], 0);
    const mx = Math.max(1, ...malhasOrd.map((x) => x[1]));
    const porEmp = {};
    notif.forEach((n) => { if (n.status === 'fora' || n.status === 'resolvido') return; const k = n.cnpj || n.nome;
      const g = porEmp[k] = porEmp[k] || { nome: n.nome, cnpj: n.cnpj, ie: n.ie, pe: 0, ida: [0, 0, 0, 0], co: 0, in: 0, nv: 0 };
      if (n.status === 'pendente') { g.pe++; g.ida[idade(n)]++; } if (n.status === 'contestado') g.co++; if (n.status === 'indeferido') g.in++; if (ehNova(n)) g.nv++; });
    const topE = Object.values(porEmp).sort((a, b) => (b.pe - a.pe) || (b.in - a.in)).slice(0, 6);
    const empresas = [...new Map(notif.map((n) => [n.cnpj || n.nome, n.nome])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
    const malhas = [...new Set(notif.map((n) => n.desc))].sort();
    const t = F.busca.toLowerCase();
    const vis = notif.filter((n) => (F.filtro === 'novas' ? ehNova(n) : n.status === F.filtro)
      && (!F.emp || (n.cnpj || n.nome) === F.emp) && (!F.malha || n.desc === F.malha)
      && (!t || `${n.nome} ${n.cnpj} ${n.ie} ${n.codigo} ${n.desc}`.toLowerCase().includes(t)))
      .sort((a, b) => (a.primeiraVez || '').localeCompare(b.primeiraVez || '') || a.nome.localeCompare(b.nome));
    const chip = (k, rot, n) => `<button class="fc-f${F.filtro === k ? ' on' : ''}" data-f="${k}">${rot} (${n})</button>`;
    const anima = F.anim; F.anim = false;                     // movimento só ao abrir/ler, não a cada filtro
    const cnt = (v) => (anima ? ` data-cnt="${v}"` : '');
    // há quanto tempo as pendentes estão abertas (desde que apareceram pela primeira vez)
    const faixas = [['até 30 dias', 0, 30, '#fde68a'], ['31 a 90 dias', 31, 90, '#fbbf24'], ['91 a 180 dias', 91, 180, '#f97316'], ['mais de 180 dias', 181, 1e9, '#be123c']]
      .map(([t, a, b, cor]) => ({ t, cor, n: pend.filter((n) => { const d = dias(n.primeiraVez); return d >= a && d <= b; }).length }));
    const quando = meta ? new Date(meta.ultimaLeitura).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '';
    const kp = (k, n, rot) => `<button class="fh-k${F.filtro === k ? ' on' : ''}" data-f="${k}"><b${cnt(n)}>${n}</b><span>${rot}</span></button>`;
    const mxE = Math.max(1, ...topE.map((g) => g.pe));
    const COR = faixas.map((f) => f.cor);
    // barra empilhada pela idade (cores das faixas)
    const pilha = (v, larg, i) => { const t = soma(v) || 1; return `<span class="fh-st" style="width:${larg.toFixed(1)}%;animation-delay:${0.3 + i * 0.06}s">${v.map((x, j) => x ? `<i style="width:${(x / t * 100).toFixed(2)}%;background:${COR[j]}" title="${faixas[j].t}: ${x}"></i>` : '').join('')}</span>`; };
    const btns = `<div class="fh-bt">
          ${adm ? `<label class="fh-chk" title="Abre a janela da consulta para acompanhar a entrada no portal (ajuda no primeiro uso)"><input type="checkbox" id="fcVer"${F.est.mostrarJanela ? ' checked' : ''}> Mostrar a janela</label>
          <button id="fcPortal">Abrir o portal ↗</button>` : ''}
          ${meta ? '<button id="fcHtml">Exportar HTML</button><button id="fcPdf">Exportar PDF</button>' : ''}
          <button class="g" id="fcLer"${F.semCert ? ' disabled title="Precisa do e-CPF do contador instalado neste computador"' : F.lendo || (F.lote && F.lote.rodando) ? ' disabled' : ''}>${F.lendo ? 'Lendo…' : '▶ Ler notificações'}</button></div>`;
    const titulo = `<div class="fh-tt">${LOGO}<div><span>SEFIN-RO · FISCONFORME</span>
          <p>Todas as empresas vinculadas ao contador · ${e(est.nome || 'contador')}${est.cpf ? ` (e-CPF ${fmtCpf(est.cpf)})` : ''}</p></div></div>`;
    $('#fcRaiz').innerHTML = `
      ${meta ? `<div class="fh-hero fh-a2${anima ? ' fh-in' : ''}">
        <div class="fh-dn">${anel(faixas, c.pendente)}<div class="fh-dc"><b${cnt(c.pendente)}>${c.pendente}</b><small>pendente${c.pendente === 1 ? '' : 's'}<br>${empsPend} empresa${empsPend === 1 ? '' : 's'}</small></div></div>
        <div>${titulo}
          <h4 class="fh-h4" title="Contado desde o dia em que o sistema encontrou a notificação no portal">Há quanto tempo estão pendentes</h4>
          <div class="fh-lg">${faixas.map((f) => `<div><span><i style="background:${corTopo(f.cor)}"></i>${f.t}</span><b>${f.n}</b></div>`).join('')}</div>
          <div class="fh-ks">${kp('novas', c.novas, 'Novas na última leitura')}${kp('contestado', c.contestado, 'Contestadas')}${kp('indeferido', c.indeferido, 'Indeferidas · regularizar')}${kp('resolvido', c.resMes, 'Resolvidas no mês')}</div></div>
        <div class="fh-dir">${btns}${grafico(notif, meta, pend)}
          <small class="fh-rod">Última leitura ${e(quando)}${meta.por ? ' · ' + e(meta.por) : ''} · automática todos os dias às 07:45, 10:45, 13:45 e 16:45 · o sistema consulta só as listas, sem abrir a notificação</small></div>
      </div>` : `<div class="fh-hero${anima ? ' fh-in' : ''}"><div>${titulo}<h2 class="fh-h2">Notificações do Fisconforme</h2></div><div>${btns}</div></div>`}
      ${F.semCert ? `<div class="fc-alerta"><b>O certificado do contador não está instalado neste computador.</b> Você está vendo a última leitura salva. Para ler de novo ou visualizar uma notificação no portal, use um computador com o e-CPF do contador instalado. Nada foi consultado.</div>` : ''}
      <div class="fc-prog" id="fcProg"${F.lendo ? '' : ' hidden'}><i></i><span>${e(F.lendo ? (F.progTxt || 'Lendo…') : '')}</span></div>
      ${!meta ? `<div class="fc-vazio"><b>Nenhuma leitura ainda.</b> Clique em “Ler notificações”: o sistema consulta o portal com o e-CPF do contador e traz as listas de pendentes, contestadas, indeferidas e resolvidas de todas as empresas (leva alguns minutos).</div>` : `
      <div class="fh-g2${anima ? ' fh-in' : ''}">
        <div class="fc-card"><h3>Pendentes por malha <small>· a cor mostra a idade · clique para filtrar</small></h3>
          <div class="fh-leg">${faixas.map((f) => `<span><i style="background:${f.cor}"></i>${f.t}</span>`).join('')}</div>
          ${topM.map(([m, n, v], i) => `<div class="fh-ml${F.malha === m ? ' on' : ''}" data-mm="${e(m)}" style="animation-delay:${0.12 + i * 0.06}s"><span class="fh-n">${i + 1}</span>
            <div>${e(m)}${pilha(v, n / mx * 100, i)}</div><b>${n}</b></div>`).join('') || '<p class="fc-sub">Nenhuma pendente.</p>'}
          ${resto ? `<div class="fh-ml fh-out"><span class="fh-n">+</span><div>Outras (${malhasOrd.length - 6} malhas)${pilha(malhasOrd.slice(6).reduce((a, x) => a.map((y, j) => y + x[2][j]), [0, 0, 0, 0]), Math.min(100, resto / mx * 100), 6)}</div><b>${resto}</b></div>` : ''}</div>
        <div class="fc-card"><h3>Empresas com mais pendências <small>· a cor mostra a idade · clique para filtrar</small></h3>
          ${topE.map((g, i) => `<div class="fh-ec${F.emp === (g.cnpj || g.nome) ? ' on' : ''}" data-ee="${e(g.cnpj || g.nome)}" style="animation-delay:${0.12 + i * 0.06}s"><div><b>${e(g.nome)}</b><small>${g.cnpj ? 'CNPJ ' + fmtCnpj(g.cnpj) + ' · ' : ''}IE ${e(g.ie)}${g.in ? ` · <em class="in">${g.in} indeferida${g.in > 1 ? 's' : ''}</em>` : ''}${g.co ? ` · <em class="co">${g.co} contestada${g.co > 1 ? 's' : ''}</em>` : ''}${g.nv ? ` · <em>${g.nv} nova${g.nv > 1 ? 's' : ''}</em>` : ''}</small></div>
            <div class="fh-sb">${pilha(g.ida, g.pe / mxE * 100, i)}</div>
            <b>${g.pe}</b></div>`).join('') || '<p class="fc-sub">Nenhuma empresa com pendência.</p>'}</div>
      </div>
      <div class="fc-card">
        <h3>Notificações</h3>
        <div class="fc-flt">${chip('pendente', 'Pendentes', c.pendente)}${chip('novas', 'Novas', c.novas)}${chip('contestado', 'Contestadas', c.contestado)}${chip('indeferido', 'Indeferidas', c.indeferido)}${chip('resolvido', 'Resolvidas', c.resolvido)}${c.fora ? chip('fora', 'Saíram das listas', c.fora) : ''}
          <select id="fcEmp" class="fc-sel"><option value="">Todas as empresas</option>${empresas.map(([k, n]) => `<option value="${e(k)}"${F.emp === k ? ' selected' : ''}>${e(n)}</option>`).join('')}</select>
          <select id="fcMalha" class="fc-sel"><option value="">Todas as malhas</option>${malhas.map((m) => `<option${F.malha === m ? ' selected' : ''}>${e(m)}</option>`).join('')}</select>
          <input id="fcBusca" class="fc-sel" placeholder="Buscar empresa, CNPJ, IE ou código" value="${e(F.busca)}"></div>
        <div id="fcLoteBox">${barraLote()}</div>
        <div class="fc-lista"><div class="fc-lh"><label class="fc-ck"><input type="checkbox" id="fcSelVis" title="Marcar todas desta lista"${vis.length && vis.slice(0, F.mostrar).every((n) => n.status === 'fora' || F.sel.has(n.codigo)) ? ' checked' : ''}></label><span>Marcar todas desta lista · ${vis.length} notificaç${vis.length === 1 ? 'ão' : 'ões'}</span></div>
        ${vis.slice(0, F.mostrar).map((n) => linha(n)).join('') || '<div class="fc-sub" style="text-align:center;padding:18px">Nada neste filtro.</div>'}
        </div>
        ${vis.length > F.mostrar ? `<button class="act inv-export" id="fcMais" style="margin:10px auto;display:block">Mostrar mais (${vis.length - F.mostrar})</button>` : ''}
        <div class="fc-aviso">⚠ O sistema consulta só as listas do portal e <b>nunca abre a notificação sozinho</b>: abrir o conteúdo conta como ciência e começa o prazo (Decreto 23.856/2019, art. 3º, § 3º). “Entenda esta malha” explica sem abrir nada. “Visualizar” abre a notificação no portal — <b>dá ciência</b> — e só roda depois da sua confirmação.</div>
      </div>`}`;
    if (anima) $('#fcRaiz').querySelectorAll('[data-cnt]').forEach((el) => {
      const fim = +el.dataset.cnt; let t0 = null;
      const passo = (t) => { if (!t0) t0 = t; const k = Math.min(1, (t - t0) / 1000); el.textContent = Math.round(fim * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(passo); };
      el.textContent = '0'; requestAnimationFrame(passo);
    });
    ligar(vis);
  }

  function linha(n) {
    const [rot, cls] = ST[n.status] || [n.status, ''];
    const nova = ehNova(n) ? '<span class="fc-c nv">Nova</span> ' : '';
    const d = dias(n.primeiraVez);
    const ab = F.aberto === n.codigo;
    const expl = (F.d.explicMalha[(n.malha || '')] || {}).texto;
    const podeSel = n.status !== 'fora';
    const rs = window.FC_RESUMO ? window.FC_RESUMO(n.malha, n.desc) : null;
    const comp = per(n.periodo);
    return `<div class="fc-it st-${cls}${ab ? ' fc-on' : ''}${F.sel.has(n.codigo) ? ' fc-sel' : ''}">
      <label class="fc-ck"><input type="checkbox" data-s="${e(n.codigo)}"${F.sel.has(n.codigo) ? ' checked' : ''}${podeSel && !(F.lote && F.lote.rodando) ? '' : ' disabled'}${podeSel ? '' : ' title="Saiu das listas do portal"'}></label>
      <div class="fc-ib">
        <div class="fc-l1">${comp ? `<span class="fc-comp">Competência ${e(comp)}</span>` : ''}<h4>${e(n.desc)}</h4></div>
        <div class="fc-emp2">${e(n.nome)} · ${n.cnpj ? 'CNPJ ' + fmtCnpj(n.cnpj) + ' · ' : ''}IE ${e(n.ie)} · cód. ${e(n.codigo)}${n.cienciaEm ? ` · <b class="fc-ci">ciência em ${dBr(n.cienciaEm)}${n.prazo ? ` · prazo ${e(n.prazo)}` : ''}</b>` : ''}</div>
        ${rs ? `<div class="fc-res">${e(rs[0])} <b>O que fazer:</b> ${e(rs[1])}</div>` : '<div class="fc-res fc-res0">Clique em “Entenda esta malha” para a explicação desta notificação.</div>'}
      </div>
      <div class="fc-ir">
        <div>${nova}<span class="fc-c ${cls}">${rot}</span></div>
        <small>encontrada em ${dBr(n.primeiraVez)} · ${d === 0 ? 'hoje' : `há ${d} dia${d > 1 ? 's' : ''}`}</small>
        <div class="fc-ac"><button class="fc-b" data-x="${e(n.codigo)}">${ab ? 'Fechar' : 'Entenda esta malha'}</button>
        ${n.detalhe ? `<button class="fc-b" data-v="${e(n.codigo)}" data-ja="1">Ver notificação</button>` : `<button class="fc-b fc-bv" data-v="${e(n.codigo)}"${F.semCert ? ' disabled title="Precisa do e-CPF do contador instalado neste computador"' : ''}>Visualizar</button>`}
        <button class="fc-b fc-bpdf" data-pdf="${e(n.codigo)}" ${n.detalhe ? 'title="Gera o PDF da notificação para encaminhar ao cliente"' : 'disabled title="Primeiro visualize a notificação (dá ciência): o PDF usa o conteúdo lido do portal"'}>📄 PDF para o cliente</button></div>
        <div class="fc-lc" id="fcL${e(n.codigo)}">${celLote(n.codigo)}</div>
      </div>
      ${ab ? `<div class="fc-det2">
        ${n.detalhe ? `<div class="fc-box"><h4>Notificação (aberta em ${e(n.cienciaEm || '')}${n.cienciaPor ? ' por ' + e(n.cienciaPor) : ''})</h4><pre>${e(n.detalhe)}</pre></div>` : ''}
        <div class="fc-box"><h4>${n.explicacao ? 'Explicação desta notificação' : 'Entenda esta malha'}</h4><div class="fc-ex" id="fcEx">${n.explicacao ? fmt(n.explicacao) : (expl ? fmt(expl) : '<span class="fc-sub">Preparando a explicação…</span>')}</div></div>
      </div>` : ''}
    </div>`;
  }
  const fmt = (t) => e(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n{2,}/g, '<br><br>').replace(/\n/g, '<br>');

  function ligar(vis) {
    const q = (s) => $('#fcRaiz').querySelectorAll(s);
    $('#fcLer').onclick = ler;
    if ($('#fcPortal')) $('#fcPortal').onclick = () => window.fiscocont.fisconforme.abrirPortal();
    if ($('#fcVer')) $('#fcVer').onchange = async (ev) => { await window.fiscocont.fisconforme.mostrarJanela(ev.target.checked); F.est.mostrarJanela = ev.target.checked; };
    if (!F.d.meta) return;
    $('#fcHtml').onclick = () => exportar('html');
    $('#fcPdf').onclick = () => exportar('pdf');
    const rola = () => { const t = $('#fcRaiz .fc-lista'); if (t) t.scrollIntoView({ behavior: 'smooth', block: 'start' }); };
    q('.fc-f').forEach((b) => b.onclick = () => { F.filtro = b.dataset.f; F.mostrar = 120; desenhar(); });
    q('[data-g]').forEach((b) => b.onclick = () => { F.graf = b.dataset.g; desenhar(); });
    q('.fh-k').forEach((b) => b.onclick = () => { F.filtro = F.filtro === b.dataset.f ? 'pendente' : b.dataset.f; F.mostrar = 120; desenhar(); rola(); });
    q('[data-mm]').forEach((b) => b.onclick = () => { F.malha = F.malha === b.dataset.mm ? '' : b.dataset.mm; F.filtro = 'pendente'; desenhar(); if (F.malha) rola(); });
    q('[data-ee]').forEach((b) => b.onclick = () => { F.emp = F.emp === b.dataset.ee ? '' : b.dataset.ee; desenhar(); if (F.emp) rola(); });
    $('#fcEmp').onchange = (ev) => { F.emp = ev.target.value; desenhar(); };
    $('#fcMalha').onchange = (ev) => { F.malha = ev.target.value; desenhar(); };
    $('#fcBusca').onchange = (ev) => { F.busca = ev.target.value; desenhar(); };
    q('.fc-br[data-m]').forEach((b) => b.onclick = () => { F.malha = b.dataset.m; F.filtro = 'pendente'; desenhar(); });
    q('.fc-emp').forEach((b) => b.onclick = () => { F.emp = b.dataset.e; desenhar(); });
    const mais = $('#fcMais'); if (mais) mais.onclick = () => { F.mostrar += 200; desenhar(); };
    q('[data-x]').forEach((b) => b.onclick = () => abrir(b.dataset.x));
    q('[data-v]').forEach((b) => b.onclick = () => (b.dataset.ja ? abrir(b.dataset.v) : visualizar(b.dataset.v)));
    q('[data-pdf]').forEach((b) => b.onclick = () => pdfCliente(b.dataset.pdf));
    q('[data-s]').forEach((b) => b.onchange = () => { if (b.checked) F.sel.add(b.dataset.s); else F.sel.delete(b.dataset.s); const x = $('#fcLoteBox'); if (x) { x.innerHTML = barraLote(); ligarLote(); } b.closest('.fc-it').classList.toggle('fc-sel', b.checked); });
    const sv = $('#fcSelVis'); if (sv) sv.onchange = () => { vis.slice(0, F.mostrar).filter((n) => n.status !== 'fora').forEach((n) => (sv.checked ? F.sel.add(n.codigo) : F.sel.delete(n.codigo))); desenhar(); };
    ligarLote();
  }

  // PDF para o cliente: a orientação vem preenchida com a explicação do sistema; a equipe revisa antes de gerar
  function textoOrientacao(n) {
    let t = n.explicacao || (F.d.explicMalha[n.malha || ''] || {}).texto || '';
    t = t.replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#+\s*/gm, '').replace(/^\s*[-*]\s+/gm, '• ');
    t = t.split('[EMPRESA]').join(n.nome || 'a empresa').split('[CNPJ]').join(fmtCnpj(n.cnpj) || 'CNPJ').split('[IE]').join(n.ie || 'IE');
    return t.trim();
  }
  function pdfCliente(cod) {
    const n = F.d.notif.find((x) => x.codigo === cod);
    if (!n || !n.detalhe) return;
    const m = document.createElement('div'); m.className = 'fc-modal';
    m.innerHTML = `<div class="fc-mc"><h3>PDF da notificação para o cliente</h3>
      <div class="fc-sub">${e(n.nome)} · notificação ${e(n.codigo)} · ${e(n.desc)}${n.prazo ? ` · prazo ${e(n.prazo)}` : ''}</div>
      <label>Orientação da Liddera <small>revise antes de gerar · deixe em branco para sair só a notificação</small></label>
      <textarea id="fcOr" rows="11"></textarea>
      <div class="fc-mb"><button class="fc-b" id="fcOrNao">Cancelar</button><button class="fc-b fc-bpdf" id="fcOrSim">📄 Gerar PDF</button></div></div>`;
    document.body.appendChild(m);
    const ta = m.querySelector('#fcOr'); ta.value = textoOrientacao(n); ta.focus();
    m.querySelector('#fcOrNao').onclick = () => m.remove();
    m.onclick = (ev) => { if (ev.target === m) m.remove(); };
    m.querySelector('#fcOrSim').onclick = async (ev) => {
      ev.target.disabled = true; ev.target.textContent = 'Gerando…';
      const r = await window.fiscocont.fisconforme.pdfCliente(cod, ta.value);
      ev.target.disabled = false; ev.target.textContent = '📄 Gerar PDF';
      if (r && r.error) { toast(r.error, true); return; }
      if (r && r.canceled) return;
      m.remove(); toast('PDF salvo e aberto: é só anexar e encaminhar ao cliente.');
    };
  }

  async function abrir(cod) {
    if (F.aberto === cod) { F.aberto = ''; desenhar(); return; }
    F.aberto = cod; desenhar();
    const n = F.d.notif.find((x) => x.codigo === cod);
    if (!n || n.explicacao || (F.d.explicMalha[n.malha] || {}).texto) return;
    const r = await window.fiscocont.fisconforme.explicarMalha(n.malha, n.desc);
    if (r && r.error) { const el = $('#fcEx'); if (el) el.innerHTML = `<span class="fc-sub">${e(r.error)}</span>`; return; }
    F.d.explicMalha[n.malha || ''] = { texto: r.texto };
    if (F.aberto === cod) desenhar();
  }

  async function visualizar(cod) {
    const n = F.d.notif.find((x) => x.codigo === cod);
    if (!n) return;
    if (!confirm(`Abrir a notificação ${cod} no portal da SEFIN?\n\n${n.nome}\n${n.desc} · ${per(n.periodo)}\n\n`
      + 'ATENÇÃO: abrir o conteúdo conta como CIÊNCIA da notificação e o prazo para regularizar começa a contar a partir de hoje '
      + '(Decreto 23.856/2019, art. 3º, § 3º).\n\nContinuar?')) return;
    const prog = $('#fcProg'); prog.hidden = false; prog.querySelector('span').textContent = 'Abrindo a notificação no portal…';
    const r = await window.fiscocont.fisconforme.visualizar(cod);
    prog.hidden = true;
    if (r && r.error) { toast(r.error, true); return; }
    Object.assign(n, { detalhe: r.detalhe, cienciaEm: r.cienciaEm, prazo: r.prazo, explicacao: r.explicacao });
    F.aberto = cod; desenhar();
  }

  // ------------------------------------------------------------------ relatório (HTML com movimento ou PDF)
  // Respeita os filtros de empresa e malha da tela. Traz pendentes, contestadas e indeferidas.
  function relatorio() {
    const { notif, meta } = F.d;
    const base = notif.filter((n) => (!F.emp || (n.cnpj || n.nome) === F.emp) && (!F.malha || n.desc === F.malha));
    const ativos = base.filter((n) => ['pendente', 'contestado', 'indeferido'].includes(n.status));
    const c = { pendente: 0, contestado: 0, indeferido: 0 };
    ativos.forEach((n) => { c[n.status]++; });
    const novas = ativos.filter(ehNova).length;
    const porM = {}; ativos.forEach((n) => { porM[n.desc] = (porM[n.desc] || 0) + 1; });
    const ms = Object.entries(porM).sort((a, b) => b[1] - a[1]);
    const mx = Math.max(1, ...ms.map((x) => x[1]));
    const porE = new Map();
    ativos.forEach((n) => { const k = n.cnpj || n.nome; if (!porE.has(k)) porE.set(k, { nome: n.nome, cnpj: n.cnpj, ie: n.ie, l: [] }); porE.get(k).l.push(n); });
    const emps = [...porE.values()].sort((a, b) => b.l.length - a.l.length || a.nome.localeCompare(b.nome));
    const so1 = emps.length === 1 ? emps[0] : null;
    const titulo = so1 ? so1.nome : 'Todas as empresas';
    const quando = meta ? new Date(meta.ultimaLeitura).toLocaleString('pt-BR').slice(0, 17).replace(',', '') : '';
    const rotST = { pendente: 'Pendente', contestado: 'Contestada', indeferido: 'Indeferida' };
    const css = `*{box-sizing:border-box}body{margin:0;font-family:'Segoe UI',Inter,Arial,sans-serif;background:#f3f5fb;color:#141b2d;padding:28px 32px}
      .hd{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:3px solid #0369a1;padding-bottom:14px;margin-bottom:18px}
      .tag{font-size:11px;font-weight:800;letter-spacing:.08em;color:#0369a1;background:#e0f2fe;padding:3px 10px;border-radius:20px}
      h1{margin:8px 0 2px;font-size:22px}.sub{color:#5a6785;font-size:12.5px}.esc{text-align:right;font-size:12px;color:#5a6785}.esc b{display:block;font-size:14px;color:#1f2a5a}
      .k{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}
      .k div{background:#fff;border-radius:14px;padding:14px 16px;border-top:4px solid var(--c);box-shadow:0 10px 26px -18px rgba(30,40,90,.35);animation:sobe .6s both}
      .k div:nth-child(2){animation-delay:.08s}.k div:nth-child(3){animation-delay:.16s}.k div:nth-child(4){animation-delay:.24s}
      .k b{display:block;font-size:28px;color:var(--c)}.k span{font-size:12.5px;font-weight:600;color:#5a6785}
      .card{background:#fff;border-radius:16px;padding:16px 18px;margin-bottom:16px;box-shadow:0 10px 26px -18px rgba(30,40,90,.35);animation:sobe .6s .2s both;break-inside:avoid}
      h2{font-size:15px;margin:0 0 10px;color:#0c4a6e}
      .br{display:grid;grid-template-columns:320px 1fr 40px;gap:10px;align-items:center;font-size:12.5px;margin:7px 0}
      .br i{height:10px;background:#eef0f6;border-radius:6px;overflow:hidden;display:block}.br em{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,#38bdf8,#0369a1);animation:enche 1.1s .3s ease-out both}
      .br b{text-align:right}
      .emp{margin-top:14px}.emp h3,.emp small{display:block;break-after:avoid}tr{break-inside:avoid}thead{display:table-header-group}.lista{break-inside:auto}.emp h3{margin:0;font-size:13.5px}.emp small{color:#5a6785;font-size:11.5px}
      table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:12px;margin-top:6px}th{text-align:left;font-size:10.5px;color:#8a93ad;text-transform:uppercase;padding:6px;border-bottom:1.5px solid #e5e9f1}
      td{padding:7px 6px;border-bottom:1px solid #eef0f6}
      .s{font-weight:800;font-size:11px;padding:2px 8px;border-radius:7px}.s.pendente{background:#fff7e6;color:#9a5b00}.s.contestado{background:#eef2ff;color:#4338ca}.s.indeferido{background:#fef2f2;color:#b91c1c}
      .nv{background:#ecfeff;color:#0e7490;font-weight:800;font-size:11px;padding:2px 8px;border-radius:7px;margin-left:4px}
      .rod{margin-top:18px;font-size:11px;color:#8a93ad;line-height:1.5}
      @keyframes sobe{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}@keyframes enche{from{width:0}}
      @media print{body{background:#fff;padding:0}.card,.k div{box-shadow:none;border:1px solid #e5e9f1}}`;
    const conta = `<script>document.querySelectorAll('[data-n]').forEach(function(el){if(document.body.dataset.pdf){return}var f=+el.dataset.n,t0=null;
      function p(t){if(!t0)t0=t;var k=Math.min(1,(t-t0)/900);el.textContent=Math.round(f*(1-Math.pow(1-k,3)));if(k<1)requestAnimationFrame(p)}el.textContent='0';requestAnimationFrame(p)})<\/script>`;
    return `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Fisconforme · ${e(titulo)}</title><style>${css}</style></head><body>
      <div class="hd"><div><span class="tag">SEFIN-RO · FISCONFORME</span><h1>Notificações do Fisconforme · ${e(titulo)}</h1>
        <div class="sub">${so1 ? `${so1.cnpj ? 'CNPJ ' + fmtCnpj(so1.cnpj) + ' · ' : ''}IE ${e(so1.ie)} · ` : `${emps.length} empresa(s) · `}${F.malha ? 'Malha: ' + e(F.malha) + ' · ' : ''}posição de ${e(quando)}</div></div>
        <div class="esc"><b>Liddera | Inteligência em Negócios</b>Decreto 23.856/2019 (SEFIN-RO)</div></div>
      <div class="k"><div style="--c:#d97706"><b data-n="${c.pendente}">${c.pendente}</b><span>Pendentes</span></div><div style="--c:#0e7490"><b data-n="${novas}">${novas}</b><span>Novas na última leitura</span></div>
        <div style="--c:#4338ca"><b data-n="${c.contestado}">${c.contestado}</b><span>Contestadas</span></div><div style="--c:#dc2626"><b data-n="${c.indeferido}">${c.indeferido}</b><span>Indeferidas</span></div></div>
      ${ms.length ? `<div class="card"><h2>Por malha</h2>${ms.map(([m, n]) => `<div class="br"><span>${e(m)}</span><i><em style="width:${(n / mx * 100).toFixed(1)}%"></em></i><b>${n}</b></div>`).join('')}</div>` : ''}
      <div class="card lista"><h2>Notificações por empresa</h2>${emps.map((g) => `<div class="emp"><h3>${e(g.nome)}</h3><small>${g.cnpj ? 'CNPJ ' + fmtCnpj(g.cnpj) + ' · ' : ''}IE ${e(g.ie)} · ${g.l.length} notificação(ões)</small>
        <table><colgroup><col style="width:9%"><col style="width:37%"><col style="width:9%"><col style="width:14%"><col style="width:12%"><col style="width:19%"></colgroup><thead><tr><th>Código</th><th>Malha / descrição</th><th>Período</th><th>Situação</th><th>Encontrada em</th><th>Ciência / prazo</th></tr></thead>
        ${g.l.sort((a, b) => (a.periodo || '').localeCompare(b.periodo || '')).map((n) => { const rs = window.FC_RESUMO ? window.FC_RESUMO(n.malha, n.desc) : null; return `<tr><td>${e(n.codigo)}</td><td>${e(n.desc)}${rs ? `<div style="font-size:10.5px;color:#475569;margin-top:2px">${e(rs[0])} <b>O que fazer:</b> ${e(rs[1])}</div>` : ''}</td><td>${per(n.periodo)}</td>
          <td><span class="s ${n.status}">${rotST[n.status]}</span>${ehNova(n) ? '<span class="nv">Nova</span>' : ''}</td><td>${dBr(n.primeiraVez)}</td>
          <td>${n.cienciaEm ? dBr(n.cienciaEm) + (n.prazo ? ' · prazo ' + e(n.prazo) : '') : '—'}</td></tr>`; }).join('')}</table></div>`).join('') || '<p>Nenhuma notificação ativa.</p>'}</div>
      <div class="rod">Pagar ou regularizar dentro do prazo exclui a notificação e afasta a multa moratória (Decreto 23.856/2019, art. 3º, §§ 1º e 2º). A notificação é considerada recebida quando o conteúdo é aberto no portal ou 15 dias após o aviso no Domicílio Eletrônico Tributário (art. 3º, §§ 3º e 4º).<br>Gerado pelo FiscoCont+ em ${new Date().toLocaleString('pt-BR').slice(0, 17).replace(',', '')}.</div>
      ${conta}</body></html>`;
  }
  async function exportar(fmt) {
    const html = relatorio();
    const nomeEmp = F.emp ? ((F.d.notif.find((n) => (n.cnpj || n.nome) === F.emp) || {}).nome || 'empresa') : 'todas as empresas';
    const r = await window.fiscocont.fisconforme.exportar(html, fmt, `Fisconforme - ${nomeEmp} - ${new Date().toLocaleDateString('pt-BR').replace(/\//g, '-')}`);
    if (r && r.error) toast(r.error, true); else if (r && r.ok) toast(fmt === 'pdf' ? 'PDF salvo.' : 'HTML salvo.');
  }

  async function ler() {
    F.lendo = true; F.progTxt = 'Iniciando…'; desenhar();
    const r = await window.fiscocont.fisconforme.ler();
    F.lendo = false; F.progTxt = '';
    desenhar();
    if (r && r.error) {
      toast(r.error, true);
      if (/fisconforme_log/.test(r.error) && ehAdm() && confirm('Abrir a pasta com o print e o passo a passo da consulta?')) window.fiscocont.fisconforme.pastaDados();
      return;
    }
    toast(`Leitura concluída: ${r.contagens.pendente} pendente(s)${r.novas ? ` · ${r.novas} nova(s)` : ''}.`);
    await carregar();
  }

  window._fiscEntrar = entrar;
})();
