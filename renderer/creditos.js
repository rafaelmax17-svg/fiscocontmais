// 2.6.10 — Controle de Créditos (submódulo da Correção da EFD-Contribuições): confere o 1100/1500 do mês atual com o
// saldo final do mês anterior e, se pedir, refaz o controle do mês atual (motor em python/efd_creditos.py).
(function () {
  const api = () => window.fiscocont.fiscal;
  const el = (s) => document.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const brl = (v) => (Number(v) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const per = (p) => (p && p.length === 6 ? `${p.slice(0, 2)}/${p.slice(2)}` : p || '');
  const ini = (d) => (d && d.length === 8 ? `${d.slice(2, 4)}/${d.slice(4)}` : '');
  const cnpjF = (c) => (c && c.length === 14 ? c.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5') : c || '');
  const TIPO = { '01': 'alíquota básica', '02': 'alíquotas diferenciadas', '03': 'alíquota por unidade', '04': 'estoque de abertura', '05': 'embalagens para revenda',
    '06': 'presumido da agroindústria', '07': 'outros presumidos', '08': 'importação', '09': 'atividade imobiliária', '99': 'outros' };
  const VINC = { 1: 'receita tributada no mercado interno', 2: 'receita não tributada no mercado interno', 3: 'receita de exportação' };
  const descCod = (c) => `${TIPO[String(c).slice(1)] || 'crédito'} · ${VINC[String(c)[0]] || ''}`;
  const est = { ant: null, atual: null, res: null, corr: null };

  function aba(qual) {
    document.querySelectorAll('[data-cc-aba]').forEach((b) => b.classList.toggle('on', b.dataset.ccAba === qual));
    el('#ccAbaCorretor').hidden = qual !== 'corretor';
    el('#ccAbaCreditos').hidden = qual !== 'creditos';
    if (qual === 'creditos') desenha();
  }

  function cartao(lado) {
    const f = est[lado];
    const n = lado === 'ant' ? 1 : 2;
    const tit = lado === 'ant' ? 'Mês anterior' : 'Mês atual';
    const sub = lado === 'ant' ? 'EFD já transmitida (ou validada no PVA)' : 'EFD que vai ser transmitida';
    const usar = lado === 'atual' && window._efdCorrigida && (!f || f.path !== window._efdCorrigida.path)
      ? `<button class="cc-link" data-cc-usar>usar a EFD corrigida agora (${esc(window._efdCorrigida.nome)})</button>` : '';
    return `<div class="cc-arq ${f ? 'tem' : ''}" data-cc-pick="${lado}">
      <div class="cc-arq-n">${n}</div>
      <div class="cc-arq-cx"><div class="cc-arq-t">${tit}<span>${sub}</span></div>
        ${f ? `<div class="cc-arq-f"><b>${esc(f.empresa)}</b><div>${esc(cnpjF(f.cnpj))} · <i class="cc-comp">${esc(ini(f.ini))}</i>${f.retificadora ? ' · retificadora' : ''}</div><small>${esc(f.nome)}</small></div>`
          : '<div class="cc-arq-vz">Clique para escolher o arquivo .txt</div>'}
        ${usar}</div></div>`;
  }

  function linhaTab(l) {
    const e = l.esperado || {}, a = l.atual || {};
    const chip = { ok: ['ok', 'Confere'], diferente: ['dif', 'Diferente'], falta: ['falta', 'Falta no mês atual'], sobra: ['sobra', 'Não existe no mês anterior'] }[l.status];
    const dif = (a['12'] || 0) - (e['12'] || 0);
    const m = (c) => (l.campos || []).includes(c) ? ' class="cc-x"' : '';
    return `<tr class="st-${l.status}">
      <td><div class="cc-cred"><b>${esc(per(l.per))}</b> · ${esc(l.cod)} <span class="cc-chip ${chip[0]}">${chip[1]}</span></div><small>${esc(descCod(l.cod))}${l.orig === '02' ? ' · de sucedida' : ''}</small></td>
      <td${m('08')}>${l.esperado ? brl(e['08']) : '—'}<small>${l.atual ? `no arquivo ${brl(a['08'])}` : 'não está no arquivo'}</small></td>
      <td${m('09')}>${l.esperado ? brl(e['09']) : '—'}<small>${l.atual ? `no arquivo ${brl(a['09'])}` : ''}</small></td>
      <td><b>${l.esperado ? brl(e['12']) : '0,00'}</b></td>
      <td${m('12')}>${l.atual ? brl(a['12']) : '—'}</td>
      <td class="${Math.abs(dif) > 0.005 ? (dif > 0 ? 'cc-up' : 'cc-dn') : 'cc-zero'}">${Math.abs(dif) > 0.005 ? `${dif > 0 ? '+' : '−'} ${brl(Math.abs(dif))}` : '—'}</td>
      <td>${l.atual ? `${brl(a['13'])}<small>saldo final ${brl(a['18'])}</small>` : '—'}</td></tr>`;
  }

  function blocoTrib(t, r) {
    const dif = t.saldo_ini_atual - t.saldo_fim_anterior;
    const pa = per(r.anterior.per), pb = per(r.atual.per);
    return `<section class="cc-trib">
      <div class="cc-trib-h"><div class="cc-tag ${t.trib === 'PIS' ? 'pis' : 'cof'}">${t.trib}</div><b>Registro ${t.reg}</b>
        <span class="cc-pill ${t.diferencas ? 'warn' : 'ok'}">${t.diferencas ? `${t.diferencas} crédito(s) diferente(s)` : 'confere com o mês anterior'}</span></div>
      <div class="cc-kpis">
        <div class="cc-kpi"><small>Saldo final ${pa}</small><b>R$ ${brl(t.saldo_fim_anterior)}</b><span>o que sobrou no mês anterior</span></div>
        <div class="cc-seta">→</div>
        <div class="cc-kpi ${Math.abs(dif) > 0.005 ? 'alerta' : 'bom'}"><small>Saldo inicial ${pb}</small><b>R$ ${brl(t.saldo_ini_atual)}</b>
          <span>${Math.abs(dif) > 0.005 ? `${dif > 0 ? 'a mais' : 'a menos'}: R$ ${brl(Math.abs(dif))}` : 'igual ao mês anterior'}</span></div>
        <div class="cc-kpi"><small>Descontado em ${pb}</small><b>R$ ${brl(t.soma13)}</b><span>${Math.abs(t.soma13 - t.desc_anteriores) > 0.01 ? `no ${t.trib === 'PIS' ? 'M200' : 'M600'}: R$ ${brl(t.desc_anteriores)}` : `igual ao ${t.trib === 'PIS' ? 'M200' : 'M600'}`}</span></div>
        <div class="cc-kpi"><small>Saldo final ${pb}</small><b>R$ ${brl(t.saldo_fim_atual)}</b><span>passa para o próximo mês</span></div>
      </div>
      <div class="cc-tab-w"><table class="cc-tab"><thead><tr><th>Crédito</th><th>Apurado</th><th>Utilizado antes</th><th>Saldo esperado</th><th>Saldo no arquivo</th><th>Diferença</th><th>Usado em ${pb}</th></tr></thead>
        <tbody>${t.linhas.map(linhaTab).join('') || `<tr><td colspan="7" class="cc-vz">Nenhum crédito de meses anteriores.</td></tr>`}</tbody></table></div>
      <div class="cc-prop">${t.proprio.map((p) => `<div class="cc-prop-i ${p.ok ? 'ok' : 'dif'}"><span>${p.ok ? '✓' : '!'}</span>
        Crédito do próprio mês (${pb}) · código ${esc(p.cod)}: ${p.falta ? `não está no ${t.reg}, mas o ${t.trib === 'PIS' ? 'M100' : 'M500'} tem saldo de R$ ${brl(p.m100_sld)}`
          : `apurado R$ ${brl(p.apurado)} · ${t.trib === 'PIS' ? 'M100' : 'M500'} R$ ${brl(p.m100_disp)}${p.ok ? '' : ' — diferente'}`}</div>`).join('')}
        ${t.checks.map((c) => `<div class="cc-prop-i dif"><span>!</span>${esc(c)}</div>`).join('')}</div>
    </section>`;
  }

  function acoesHtml(c) {
    const a = c.acoes || [];
    return `<section class="cc-corr">
      <div class="cc-corr-h"><div><b>Controle do mês atual refeito</b><small>${a.length} alteração(ões) · conferido de novo: ${c.depois && c.depois.ok ? 'tudo confere ✓' : 'ainda há diferenças, veja abaixo'}</small></div>
        <button class="cc-bt verde" data-cc-baixar>⬇ Baixar EFD com os créditos acertados</button></div>
      ${(c.pendencias || []).map((p) => `<div class="cc-pend">⚠ ${esc(p)}</div>`).join('')}
      <div class="cc-acs">${a.map((x) => `<div class="cc-ac ${x.tipo}"><div class="cc-ac-t"><span class="cc-chip ${x.tipo === 'removido' ? 'falta' : x.tipo === 'incluido' ? 'sobra' : 'dif'}">${x.tipo}</span>
        <b>${esc(x.trib)} · ${esc(x.registro)}</b> ${x.per ? `crédito ${esc(per(x.per))}` : ''} ${x.cod ? `· ${esc(x.cod)}` : ''}<small>${esc(x.motivo)}</small></div>
        <code class="a">${esc(x.antes)}</code><code class="d">${esc(x.depois)}</code></div>`).join('') || '<div class="cc-vz">Nada para alterar.</div>'}</div></section>`;
  }

  function desenha() {
    const box = el('#ccAbaCreditos');
    if (!box) return;
    const r = est.res;
    let h = `<div class="cc-hero"><div class="cc-hero-ic"><svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h10M4 17h7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="18" cy="16" r="3.2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M16.6 16l1 1 1.9-2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
      <div><h2>Controle de Créditos · PIS e COFINS</h2><p>Confere o controle de créditos (1100 e 1500) do mês atual com o saldo final do mês anterior, crédito por crédito, e acerta o mês atual se estiver diferente.</p></div></div>
      <div class="cc-arqs">${cartao('ant')}<div class="cc-arqs-seta">→</div>${cartao('atual')}
        <button class="cc-bt" data-cc-rodar ${est.ant && est.atual ? '' : 'disabled'}>Conferir créditos</button></div>`;
    if (r) {
      if (r.bloqueio) h += `<div class="cc-banner erro"><b>Não dá para conferir</b>${esc(r.bloqueio)}</div>`;
      else {
        const tot = r.tributos.reduce((s, t) => s + t.diferencas + t.checks.length + t.proprio.filter((p) => !p.ok).length, 0);
        h += `<div class="cc-banner ${r.ok ? 'ok' : 'warn'}"><div class="cc-banner-ic">${r.ok ? '✓' : '!'}</div><div><b>${r.ok ? 'O controle de créditos do mês atual confere com o mês anterior' : `${tot} ponto(s) do controle de créditos não confere(m) com o mês anterior`}</b>
          ${esc(r.empresa)} · ${esc(cnpjF(r.cnpj))} · ${per(r.anterior.per)} → ${per(r.atual.per)}</div>
          ${r.ok ? '' : '<button class="cc-bt laranja" data-cc-corrigir>Corrigir o mês atual pelo mês anterior</button>'}</div>`;
        h += (r.avisos || []).map((a) => `<div class="cc-pend">ℹ ${esc(a)}</div>`).join('');
        h += r.tributos.map((t) => blocoTrib(t, r)).join('');
      }
    }
    if (est.corr) h += acoesHtml(est.corr);
    box.innerHTML = h;
    box.querySelectorAll('[data-cc-pick]').forEach((c) => c.addEventListener('click', (ev) => { if (!ev.target.closest('[data-cc-usar]')) escolher(c.dataset.ccPick); }));
    const usar = box.querySelector('[data-cc-usar]');
    if (usar) usar.onclick = async (ev) => { ev.stopPropagation(); await escolher('atual', window._efdCorrigida); };
    const rodar = box.querySelector('[data-cc-rodar]'); if (rodar) rodar.onclick = () => conferir(false);
    const corr = box.querySelector('[data-cc-corrigir]'); if (corr) corr.onclick = () => conferir(true);
    const bx = box.querySelector('[data-cc-baixar]'); if (bx) bx.onclick = baixar;
  }

  async function escolher(lado, pronto) {
    const r = pronto ? await api().credPick({ caminho: pronto.path })
      : await api().credPick({ titulo: lado === 'ant' ? 'EFD-Contribuições do mês anterior' : 'EFD-Contribuições do mês atual' });
    if (!r || r.canceled) return;
    if (r.error) { toast(r.error, true); return; }
    if (pronto) r.nome = `${String(pronto.nome || 'efd.txt').replace(/\.txt$/i, '')}_corrigido.txt (do Corretor)`;
    est[lado] = r; est.res = null; est.corr = null;
    desenha();
  }

  async function conferir(corrigir) {
    overlay(true, corrigir ? 'Refazendo o controle de créditos do mês atual…' : 'Conferindo os créditos…');
    const r = await api().credRodar({ anterior: est.ant.path, atual: est.atual.path, corrigir });
    overlay(false);
    if (!r || r.error) { toast((r && r.error) || 'Falha na conferência.', true); return; }
    if (corrigir) { est.corr = r.res; est.res = r.res.depois; toast('Controle de créditos do mês atual refeito. Baixe a EFD e valide no PVA.'); }
    else { est.res = r.res; est.corr = null; }
    desenha();
    if (corrigir) setTimeout(() => { const c = el('.cc-corr'); if (c) c.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, 50);
  }

  async function baixar() {
    const r = await api().credSalvar({ nomeOriginal: est.atual ? est.atual.nome.replace(/ \(do Corretor\)$/, '') : 'efd.txt' });
    if (!r || r.canceled) return;
    if (r.error) { toast(r.error, true); return; }
    toast(`EFD salva: ${r.path}`);
  }

  function init() {
    if (!el('#ccAbaCreditos')) return;
    document.querySelectorAll('[data-cc-aba]').forEach((b) => b.addEventListener('click', () => aba(b.dataset.ccAba)));
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
