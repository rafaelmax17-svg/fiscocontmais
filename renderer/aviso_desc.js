// 2.6.11 — Aviso de descontinuação programada (faixa no topo, janela uma vez por dia e tela do Admin em Usuários).
// Não bloqueia ninguém: o bloqueio continua sendo o botão Descontinuar.
(function () {
  const api = () => window.fiscocont && window.fiscocont.avisoDesc;
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const LID = 'img/liddera-logo-branca.png';
  const LID_COR = 'img/liddera-logo-cor.png';       // faixa amarela (2.6.12): logo colorida, sem fundo branco
  let AV = null;

  const hoje = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const dataBr = (iso) => (iso ? iso.split('-').reverse().join('/') : '');
  function dias(iso) {
    if (!iso) return null;
    const [a, m, d] = iso.split('-').map(Number);
    const alvo = new Date(a, m - 1, d), h = new Date(); h.setHours(0, 0, 0, 0);
    return Math.round((alvo - h) / 86400000);
  }
  const ls = { get: (k) => { try { return localStorage.getItem(k) || ''; } catch (_) { return ''; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} } };

  function texto(av) {
    const quando = av.data ? `em <b>${esc(dataBr(av.data))}</b>` : '<b>em breve</b>';
    return `O FiscoCont+ será descontinuado pela Liddera ${quando}. Um novo sistema web está em desenvolvimento para a Equipe.${av.msg ? ` ${esc(av.msg)}` : ''}`;
  }

  function faixaHtml(av, previa) {
    const n = dias(av.data);
    const urg = n != null && n <= 3;
    const cont = n == null ? '<b class="sm">em breve</b>' : n <= 0 ? '<b class="sm">hoje</b>' : `<b>${n}</b><span>${n === 1 ? 'dia' : 'dias'}</span>`;
    const quem = av.admin && !previa ? `<small class="avd-quem">${av.paraEquipe ? '' : 'prévia · '}visível para ${av.alvo === 'usuarios' ? `${(av.uids || []).length} usuário(s)` : 'toda a equipe'} · <a data-avd-editar>editar</a></small>` : '';
    return `<div class="avd-faixa ${urg ? 'urg' : ''}"><div class="avd-ic">${urg ? '⚠' : '📣'}</div>
      <div class="avd-tx">${urg ? '<b>Faltam poucos dias.</b> ' : '<b>Aviso da Liddera:</b> '}${texto(av)}${urg ? ' Termine o que estiver fazendo e salve seus relatórios.' : ''}${quem}</div>
      <div class="avd-cont">${cont}</div><img src="${LID_COR}" alt="Liddera">
      ${urg || previa ? '' : '<button class="avd-x" data-avd-fechar title="Fechar até amanhã">✕</button>'}</div>`;
  }

  function desenhaFaixa() {
    let w = document.getElementById('avdFaixa');
    const main = document.querySelector('main.content');
    if (!AV || !main) { if (w) w.remove(); return; }
    const n = dias(AV.data);
    const urg = n != null && n <= 3;
    if (!urg && ls.get('avd_fechado') === `${hoje()}|${AV.em}`) { if (w) w.remove(); return; }
    if (!w) {
      w = document.createElement('div'); w.id = 'avdFaixa';
      const topo = main.querySelector('header.topbar');
      if (topo) topo.insertAdjacentElement('afterend', w); else main.insertBefore(w, main.firstChild);
    }
    w.innerHTML = faixaHtml(AV);
    const x = w.querySelector('[data-avd-fechar]');
    if (x) x.onclick = () => { ls.set('avd_fechado', `${hoje()}|${AV.em}`); w.remove(); };
    const ed = w.querySelector('[data-avd-editar]');
    if (ed) ed.onclick = () => abrirAdmin();
  }

  function janela() {
    if (!AV || AV.admin || !AV.paraEquipe) return;
    const chave = `${hoje()}|${AV.em}`;
    if (ls.get('avd_visto') === chave || document.querySelector('.avd-fundo')) return;
    const n = dias(AV.data);
    const m = document.createElement('div');
    m.className = 'avd-fundo';
    m.innerHTML = `<div class="avd-mod"><div class="avd-esq"><div><div class="m">FiscoCont<b>+</b></div><div class="s">Aviso importante</div></div>
      <div><img src="${LID}" alt="Liddera"><small>Comunicado da Liddera · Inteligência em Negócios</small></div></div>
      <div class="avd-dir"><span class="avd-tag"><i></i>Descontinuação programada</span><h2>O FiscoCont+ vai ser descontinuado</h2>
      <p>${texto(AV)}</p>
      ${AV.data ? `<div class="avd-cd"><div><b>${n <= 0 ? 'hoje' : n}</b><span>${n <= 0 ? '' : n === 1 ? 'dia' : 'dias'}</span></div><div><b>${esc(dataBr(AV.data).slice(0, 5))}</b><span>data prevista</span></div></div>` : '<div class="avd-cd"><div><b class="sm">em breve</b><span>a data será avisada</span></div></div>'}
      <ul class="avd-lista"><li>Até lá, o sistema funciona normalmente.</li><li>Termine as tarefas em andamento e salve os relatórios que quiser guardar.</li><li>Vocês serão avisados quando o novo sistema estiver disponível.</li></ul>
      <div class="avd-bt"><button data-avd-ok>Entendi</button></div></div></div>`;
    document.body.appendChild(m);
    m.querySelector('[data-avd-ok]').onclick = () => { ls.set('avd_visto', chave); m.remove(); };
  }

  function aplica(d) {
    AV = d || null;
    desenhaFaixa();
    if (AV) setTimeout(janela, 1500);
    if (typeof window._avdUsuarios === 'function') window._avdUsuarios(AV);
  }

  // ------------------------------------------------------------ tela do Admin
  async function abrirAdmin(equipe) {
    const lista = equipe || (typeof window._avdEquipe === 'function' ? window._avdEquipe() : []);
    const av = AV || {};
    const m = document.createElement('div');
    m.className = 'avd-fundo';
    const marcado = new Set(av.uids || []);
    m.innerHTML = `<div class="avd-adm"><div class="avd-adm-h"><div class="avd-ic">📣</div><div><b>Avisar descontinuação</b><small>A equipe vê o aviso no topo do sistema e ao abrir. Não bloqueia ninguém.</small></div></div>
      <div class="avd-adm-b">
        <label>Quando</label>
        <div class="avd-op"><label class="avd-r"><input type="radio" name="avdQ" value="data" ${av.data || !AV ? 'checked' : ''}><b>Data prevista</b><small>mostra a contagem regressiva</small></label>
          <label class="avd-r"><input type="radio" name="avdQ" value="breve" ${AV && !av.data ? 'checked' : ''}><b>Em breve</b><small>sem data definida</small></label></div>
        <div id="avdDataW"><label>Data prevista</label><input type="date" class="avd-in" id="avdData" min="${hoje()}" value="${esc(av.data || '')}"></div>
        <label>Mensagem extra (opcional)</label><input class="avd-in" id="avdMsg" maxlength="300" placeholder="Ex.: Dúvidas, falem com o Rafael." value="${esc(av.msg || '')}">
        <label>Quem vê</label>
        <div class="avd-op"><label class="avd-r"><input type="radio" name="avdA" value="todos" ${av.alvo !== 'usuarios' ? 'checked' : ''}><b>Toda a equipe</b><small>todos os usuários ativos</small></label>
          <label class="avd-r"><input type="radio" name="avdA" value="usuarios" ${av.alvo === 'usuarios' ? 'checked' : ''}><b>Escolher usuários</b><small>só os marcados</small></label></div>
        <div id="avdUsr" class="avd-usr">${lista.map((u) => `<label><input type="checkbox" value="${esc(u.uid)}" ${marcado.has(u.uid) ? 'checked' : ''}> ${esc(u.nome || u.email)}</label>`).join('') || '<small>Nenhum usuário na equipe.</small>'}</div>
        <label>Como a equipe vai ver</label><div class="avd-prev" id="avdPrev"></div>
      </div>
      <div class="avd-adm-f"><div>${AV ? '<button class="avd-c avd-tira" data-avd-tirar>Tirar o aviso</button>' : ''}</div>
        <div><button class="avd-c" data-avd-cancelar>Cancelar</button> <button class="avd-o" data-avd-salvar>${AV ? 'Salvar aviso' : 'Ativar aviso'}</button></div></div></div>`;
    document.body.appendChild(m);
    const q = (s) => m.querySelector(s);
    const valores = () => ({
      data: q('input[name=avdQ]:checked').value === 'data' ? q('#avdData').value : '',
      msg: q('#avdMsg').value.trim(),
      alvo: q('input[name=avdA]:checked').value,
      uids: [...m.querySelectorAll('#avdUsr input:checked')].map((x) => x.value),
    });
    const prev = () => {
      const v = valores();
      q('#avdDataW').hidden = q('input[name=avdQ]:checked').value !== 'data';
      q('#avdUsr').hidden = v.alvo !== 'usuarios';
      q('#avdPrev').innerHTML = faixaHtml({ ...v, em: '' }, true);
    };
    m.querySelectorAll('input').forEach((x) => { x.addEventListener('input', prev); x.addEventListener('change', prev); });
    prev();
    q('[data-avd-cancelar]').onclick = () => m.remove();
    q('[data-avd-salvar]').onclick = async () => {
      const v = valores();
      if (q('input[name=avdQ]:checked').value === 'data' && !v.data) { toast('Escolha a data prevista (ou marque "Em breve").', true); return; }
      const r = await api().salvar(v);
      if (!r || r.error) { toast((r && r.error) || 'Não consegui salvar o aviso.', true); return; }
      m.remove();
      toast(AV ? 'Aviso atualizado: a equipe vê na hora.' : 'Aviso ativado: a equipe vê na hora (e quem estiver em versão antiga vê ao atualizar).');
    };
    const tira = q('[data-avd-tirar]');
    if (tira) tira.onclick = async () => {
      if (!confirm('Tirar o aviso de descontinuação? A faixa some para toda a equipe.')) return;
      const r = await api().remover();
      if (!r || r.error) { toast((r && r.error) || 'Não consegui tirar o aviso.', true); return; }
      m.remove();
      toast('Aviso de descontinuação retirado.');
    };
  }
  window._avisoDescAbrirAdmin = abrirAdmin;
  window._avisoDescAtual = () => AV;

  function init() {
    if (!api()) return;
    api().onMudou(aplica);
    api().atual().then((d) => { if (d) aplica(d); }).catch(() => {});
    setInterval(() => { desenhaFaixa(); janela(); }, 30 * 60 * 1000);   // a contagem muda de dia sem reabrir o sistema
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
