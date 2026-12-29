// 2.6.14 — Auditoria Tributária do SPED (equipe do Fiscal; só audita, não corrige): NCM e ICMS de RO de cada produto do
// SPED Fiscal, com a planilha para o cliente (Resumo, Ajustes, Todos os produtos, A confirmar, Vendas, Regras de RO).
// Motor em python/auditoria_tributaria.py; NCM pela descrição na nuvem (auditoriaNcm), com limite mensal definido pelo Admin.
(function () {
  const api = () => window.fiscocont && window.fiscocont.audtrib;
  const el = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const est = { sped: '', nome: '', rodando: false, pronto: false, html: '', aviso: '', status: null, resumo: null };
  const admin = () => window._ehAdminSessao && window._ehAdminSessao();
  const ICONE = 'img/menu/m-fiscal-auditsped.png';

  function cota() {
    const s = est.status;
    if (!s || s.error) return '';
    const resta = Math.max(0, (s.limite || 0) - (s.usadas || 0));
    const pct = s.limite ? Math.min(100, Math.round(100 * (s.usadas || 0) / s.limite)) : 100;
    return `<div class="at-cota${resta ? '' : ' fim'}" title="Auditorias com análise de NCM no mês, para todo o escritório">
      <span>Análise de NCM no mês</span><b>${s.usadas || 0} de ${s.limite || 0}</b><i><u style="width:${pct}%"></u></i>
      ${admin() ? '<button class="at-link" data-at-lim>alterar limite</button>' : ''}</div>`;
  }

  function desenha() {
    const r = el('#atRaiz');
    if (!r) return;
    if (est.pronto) {
      r.innerHTML = `<div class="at-bar">
          <div class="at-arq"><img src="${ICONE}" alt=""><div><b>${esc(est.nome)}</b><small>Auditoria de NCM e ICMS · pronto para enviar ao cliente</small></div></div>
          <span class="fiscal-spacer"></span>${cota()}
          <button class="act inv-export" data-at-html>HTML</button>
          <button class="act at-go" data-at-xlsx><svg viewBox="0 0 24 24"><path d="M12 4v11m0 0l-4-4m4 4l4-4M5 19h14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>Planilha para o cliente</button>
          <button class="act inv-export" data-at-nova>Outro SPED</button></div>
        ${est.aviso ? `<div class="at-aviso">${esc(est.aviso)}</div>` : ''}
        <iframe class="at-frame" id="atFrame"></iframe>`;
      el('#atFrame').srcdoc = est.html;
    } else {
      r.innerHTML = `<div class="at-hero">
          <div class="at-orb o1"></div><div class="at-orb o2"></div>
          <div class="at-hero-in">
            <img class="at-ico" src="${ICONE}" alt="">
            <h1>Auditoria Tributária do SPED</h1>
            <p>Confere o <b>NCM</b> e a <b>tributação do ICMS em Rondônia</b> de todos os produtos do SPED Fiscal e monta a planilha
            para o cliente: como está hoje e como deve ser, com a base legal. Só audita: nada no SPED é alterado.</p>
            <div class="at-passos">
              <div><em>1</em><b>NCM pela descrição</b><small>produto trocado, sem NCM, NCM de outro produto</small></div>
              <div><em>2</em><b>ICMS na venda</b><small>isento, 12%, 19,5%, 25%, ST e base reduzida pelo RICMS/RO vigente</small></div>
              <div><em>3</em><b>Cadastro e caixa</b><small>alíquota antiga de 17,5%, CEST da ST e vendas sem ICMS</small></div>
            </div>
            <div class="at-acoes">
              <button class="act at-pick${est.sped ? ' ok' : ''}" data-at-pick>${est.sped ? '✓ ' + esc(est.nome) : 'Escolher o SPED Fiscal (.txt)'}</button>
              <button class="act at-go" data-at-rodar ${est.sped && !est.rodando ? '' : 'disabled'}>Auditar</button>
            </div>
            ${cota()}
            <div class="at-prog" id="atProg" ${est.rodando ? '' : 'hidden'}><div class="at-prog-bar"><i id="atProgBar"></i></div><span id="atProgTx">Preparando…</span></div>
          </div></div>`;
    }
  }

  async function status() {
    try { est.status = await api().status(); } catch (_) { est.status = null; }
    if (!est.rodando) desenha();
  }

  async function rodar() {
    if (!est.sped || est.rodando) return;
    est.rodando = true; desenha();
    const off = api().onProgresso((p) => {
      const b = el('#atProgBar'), t = el('#atProgTx');
      if (b && p && p.pct != null) b.style.width = p.pct + '%';
      if (t && p) t.textContent = p.etapa || '';
    });
    try {
      const r = await api().analisar({ sped: est.sped });
      if (!r || r.error) { toast((r && r.error) || 'Falha na auditoria.', true); return; }
      est.html = r.html; est.aviso = r.aviso || ''; est.resumo = r.resumo || {}; est.pronto = true;
      const x = est.resumo;
      toast(`${(x.total || 0).toLocaleString('pt-BR')} produtos auditados · ${x.ncm_aj || 0} com NCM e ${x.icms_aj || 0} com ICMS a ajustar`);
    } catch (e) { toast('Falha: ' + (e.message || e), true); } finally {
      off(); est.rodando = false; desenha(); status();
    }
  }

  async function exportar(formato) {
    const r = await api().exportar({ formato });
    if (!r || r.canceled) return;
    if (r.error) { toast(r.error, true); return; }
    toast(formato === 'html' ? 'HTML salvo.' : 'Planilha salva.');
  }

  function limite(btn) {
    const box = btn.closest('.at-cota');
    const atual = (est.status && est.status.limite) || 0;
    box.innerHTML = `<span>Auditorias por mês (escritório)</span><input type="number" min="0" max="1000" value="${atual}" data-at-limv>
      <button class="at-link" data-at-limok>salvar</button>`;
    const inp = box.querySelector('[data-at-limv]'); inp.focus(); inp.select();
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') box.querySelector('[data-at-limok]').click(); if (e.key === 'Escape') desenha(); });
  }
  async function salvaLimite(btn) {
    const n = parseInt(btn.closest('.at-cota').querySelector('[data-at-limv]').value, 10);
    if (!Number.isFinite(n) || n < 0 || n > 1000) { toast('Informe um número de 0 a 1000.', true); return; }
    const r = await api().limite(n);
    if (!r || r.error) { toast((r && r.error) || 'Falha ao gravar o limite.', true); return; }
    est.status = r; desenha(); toast(`Limite: ${r.limite} auditoria(s) com análise de NCM por mês.`);
  }

  document.addEventListener('click', async (ev) => {
    const t = ev.target.closest('[data-at-pick],[data-at-rodar],[data-at-xlsx],[data-at-html],[data-at-nova],[data-at-lim],[data-at-limok]');
    if (!t || !el('#atRaiz') || !el('#atRaiz').contains(t)) return;
    if (t.matches('[data-at-pick]')) {
      const r = await api().pickSped();
      if (!r || r.canceled || !r.path) return;
      est.sped = r.path; est.nome = r.path.split(/[\\/]/).pop(); desenha();
    } else if (t.matches('[data-at-rodar]')) rodar();
    else if (t.matches('[data-at-xlsx]')) exportar('xlsx');
    else if (t.matches('[data-at-html]')) exportar('html');
    else if (t.matches('[data-at-nova]')) { est.pronto = false; est.sped = ''; est.nome = ''; est.html = ''; est.aviso = ''; desenha(); }
    else if (t.matches('[data-at-lim]')) limite(t);
    else if (t.matches('[data-at-limok]')) salvaLimite(t);
  });

  window._atEntrar = () => { if (!api()) return; if (!el('#atRaiz').innerHTML) desenha(); status(); };
})();
