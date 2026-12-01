'use strict';
// Levantamento Contador EMPRESAS-SEFIN (Admin e quem o Admin liberar em Usuários › Módulos): lê o contador informado em cada empresa no Portal do Contribuinte da
// SEFIN-RO (Alteração de contador) e cadastra o contador nas que estão sem — só quando o Admin confirma.
// Antes, confere a lista de clientes (planilha) com as procurações válidas no SSO da SEFIN (Recebidas e Emitidas).
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const doc = (d) => { const s = String(d || '').replace(/\D/g, ''); if (s.length === 11) return s.replace(/(\d{3})(\d{3})(\d{3})(\d{2})/, '$1.$2.$3-$4'); if (s.length === 14) return s.replace(/(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})/, '$1.$2.$3/$4-$5'); return s; };
  const quando = (iso) => (iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
  const S = { dados: null, busy: false, prog: '', filtro: 'todas', sel: new Set(), data: '01/01/2026', confirmar: false, ultimo: null, erro: '', info: '' };
  const SIT = { sem_proc: ['sem procuração', 'r'], sem: ['sem contador', 'r'], nosso: ['nosso contador', 'g'], outro: ['outro contador', 'w'],
    fora: ['não aparece na Alteração de contador', 'x'], erro: ['não foi possível ler', 'x'], pendente: ['ainda não levantado', 'x'], sem_ie: ['sem IE · não se aplica', 'x'] };

  function css() {
    if (document.getElementById('ctCss')) return;
    const st = document.createElement('style');
    st.id = 'ctCss';
    st.textContent = `
.ct{padding:22px 26px;max-width:1240px;color:#1f2a5a}
.ct-hd{display:flex;align-items:center;gap:14px;margin-bottom:14px}.ct-hd img{width:58px;height:58px}
.ct-hd h2{margin:0;font-size:21px}.ct-hd .sub{font-size:12.5px;color:#7a83a6}
.ct-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:#fff;border-radius:14px;padding:12px 16px;box-shadow:0 6px 18px #1f2a5a0d;margin-bottom:12px;font-size:12.5px}
.ct-bar .ct-who{flex:1;min-width:260px}.ct-bar b{color:#1f2a5a}
.ct-bt{border:0;cursor:pointer;background:linear-gradient(135deg,#e8611c,#ff9a56);color:#fff;border-radius:10px;padding:10px 18px;font-weight:700;font-size:13px}
.ct-bt.sec{background:#1f2a5a}.ct-bt:disabled{opacity:.5;cursor:default}
.ct-k{display:grid;grid-template-columns:repeat(7,1fr);gap:10px;margin-bottom:12px}
.ct-sb{font-size:12.5px;color:#3d55c4;background:#eef2ff;border-radius:10px;padding:8px 12px;margin-bottom:10px;cursor:pointer}.ct-sb.on{outline:2px solid #3d55c4}
.ct-kc{background:#fff;border-radius:14px;padding:12px 14px;box-shadow:0 6px 18px #1f2a5a0d;cursor:pointer;border:2px solid transparent}
.ct-kc.on{border-color:#e8611c}.ct-kc .n{font-size:22px;font-weight:800}.ct-kc .l{font-size:11.5px;color:#7a83a6}
.ct-kc.r .n{color:#c2410c}.ct-kc.g .n{color:#0a8a5f}.ct-kc.w .n{color:#b45309}.ct-kc.x .n{color:#7a83a6}
.ct-c{background:#fff;border-radius:16px;box-shadow:0 8px 22px #1f2a5a0d;overflow:hidden}
.ct table{width:100%;border-collapse:collapse;font-size:12.5px}.ct th{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#8a92b2;padding:9px 10px;background:#f7f9fd}
.ct td{padding:9px 10px;border-top:1px solid #f0f2f7;vertical-align:top}.ct small{color:#8a92b2}
.ct-t{display:inline-block;font-size:10.5px;font-weight:700;border-radius:6px;padding:2px 7px}
.ct-t.r{background:#fdecea;color:#b42318}.ct-t.g{background:#e7f8f1;color:#0a8a5f}.ct-t.w{background:#fff4e5;color:#b45309}.ct-t.x{background:#eef0f6;color:#5b6488}
.ct-cad{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:12px 16px;background:#fff8f2;border-bottom:1px solid #f6dcc7;font-size:12.5px}
.ct-cad input#ctData{border:1px solid #d6dbe8;border-radius:8px;padding:7px 9px;width:110px;font-size:13px}
.ct-conf{padding:14px 16px;background:#1f2a5a;color:#fff;font-size:13px;line-height:1.55}.ct-conf b{color:#ffd2b5}
.ct-conf .ct-bt{margin-right:8px}.ct-ok{padding:10px 16px;background:#e7f8f1;color:#0a6b4a;font-size:12.5px}.ct-er{padding:10px 16px;background:#fdecea;color:#b42318;font-size:12.5px}
.ct-vz{padding:28px;text-align:center;color:#8a92b2;font-size:13px}.ct-scroll{max-height:560px;overflow:auto}
.ct-prog{font-size:12.5px;color:#3d55c4;margin:0 0 10px 2px}.ct-foot{font-size:11px;color:#8a92b2;margin-top:10px;line-height:1.5}`;
    document.head.appendChild(st);
  }

  const lista = () => ((S.dados && S.dados.lista) || []).slice().sort((a, b) => (a.nome || '').localeCompare(b.nome || ''));
  const GRUPO = { outros: ['fora', 'erro', 'pendente'] };
  const naSit = (x, f) => f === 'todas' || x.situacao === f || (GRUPO[f] || []).includes(x.situacao);
  const conta = (f) => lista().filter((x) => naSit(x, f)).length;
  const ieDe = (x) => x.ieLida || x.ie;
  const ABA = { recebidas: 'Proc. Recebidas', emitidas: 'Proc. Emitidas' };

  function procCel(p) {
    if (!p) return '<small>—</small>';
    if (p.sit === 'valida') return `<span class="ct-t g">válida</span><br><small>${e(ABA[p.aba] || p.aba || '')} · pelo ${e(p.por)} · ${e(p.exp || 'sem expiração')}</small>`;
    if (p.sit === 'invalida') return `<span class="ct-t r">não vale</span><br><small>${e(p.motivo)} · ${e(ABA[p.aba] || '')}</small>`;
    return '<span class="ct-t r">sem procuração</span>';
  }

  function tabela() {
    const d = S.dados || {};
    if (!d.clientes) return '<div class="ct-vz">Carregue a lista de clientes (planilha com Nome, CNPJ e Inscrição estadual) para começar.</div>';
    if (S.filtro === 'sobra') {
      const sb = (d.procuracoes && d.procuracoes.sobra) || [];
      if (!sb.length) return '<div class="ct-vz">Todas as procurações válidas são de clientes da lista.</div>';
      return `<table><tr><th>Nome / razão social (na procuração)</th><th>CNPJ / CPF</th><th>IE</th><th>Aba</th><th>Expiração</th></tr>${sb.map((x) => `<tr>
        <td><b>${e(x.nome || '—')}</b></td><td>${e(doc(x.cnpj || x.cpf) || '—')}</td><td>${e(x.ie || '—')}</td><td>${e(ABA[x.aba] || x.aba)}</td><td>${e(x.exp || '—')}</td></tr>`).join('')}</table>`;
    }
    const L = lista().filter((x) => naSit(x, S.filtro));
    if (!L.length) return `<div class="ct-vz">${d.procuracoes ? 'Nenhum cliente nesta situação.' : 'Faça o levantamento: o sistema confere as procurações e depois o contador de cada empresa.'}</div>`;
    return `<table><tr><th style="width:26px"></th><th>Cliente</th><th>CNPJ/CPF · IE</th><th>Procuração (SSO)</th><th>Data início da escrituração</th><th>CNPJ/CPF do contador</th><th>Situação</th></tr>${L.map((x) => {
      const [rot, cl] = SIT[x.situacao] || ['—', 'x'];
      const pode = x.situacao === 'sem';
      const cad = x.cadastro ? `<br><small>${x.cadastro.ok ? '✔' : '⚠'} ${e(x.cadastro.msg)} · ${e(quando(x.cadastro.em))}${x.cadastro.por ? ` · ${e(x.cadastro.por)}` : ''}</small>` : '';
      return `<tr><td>${pode ? `<input type="checkbox" data-ie="${e(ieDe(x))}" ${S.sel.has(ieDe(x)) ? 'checked' : ''}>` : ''}</td>
        <td><b>${e(x.nome)}</b>${x.regime ? `<br><small>${e(x.regime)}</small>` : ''}${x.erro && x.situacao !== 'fora' ? `<br><small>${e(x.erro)}</small>` : ''}</td>
        <td style="white-space:nowrap">${e(doc(x.doc) || '—')}<br><small>IE ${e(x.ie || '—')}</small></td><td>${procCel(x.proc)}</td><td>${e(x.data || '—')}</td>
        <td>${x.contador ? (x.situacao === 'nosso' ? 'contador do certificado' : e(doc(x.contador))) : '—'}</td>
        <td><span class="ct-t ${cl}">${rot}</span>${cad}</td></tr>`;
    }).join('')}</table>`;
  }

  function desenha() {
    const raiz = document.getElementById('ctRaiz');
    if (!raiz) return;
    css();
    const d = S.dados || {}, m = d.meta, c = d.contador || {}, cl = d.clientes, pr = d.procuracoes;
    const semSel = lista().filter((x) => x.situacao === 'sem' && S.sel.has(ieDe(x))).length;
    const k = (f, n, l, cls) => `<div class="ct-kc ${cls} ${S.filtro === f ? 'on' : ''}" data-f="${f}"><div class="n">${n}</div><div class="l">${l}</div></div>`;
    raiz.innerHTML = `<div class="ct">
      <div class="ct-hd"><img src="img/menu/m-fiscal-contador.png" alt=""><div><h2>Levantamento Contador EMPRESAS-SEFIN</h2>
        <div class="sub">SEFIN-RO · procurações no SSO e Alteração de contador no Portal do Contribuinte · com o certificado do contador</div></div></div>
      <div class="ct-bar"><div class="ct-who">${c.ok ? `Contador do certificado: <b>${e(c.nome || 'e-CPF escolhido no Fisconforme')}</b> · CPF ${e(c.mascara)} <small>(lido do certificado)</small>`
        : '<b style="color:#b42318">Escolha o certificado (e-CPF) do contador no módulo Fisconforme.</b>'}
        <br><small>${cl ? `Lista de clientes: <b>${e(cl.arquivo)}</b> · ${cl.total} clientes · carregada em ${e(quando(cl.em))}${cl.por ? ` · ${e(cl.por)}` : ''}` : '<b style="color:#b42318">Nenhuma lista de clientes carregada.</b>'}</small>
        <br><small>${pr ? `Procurações lidas em ${e(quando(pr.lidoEm))}: <b>${pr.validas} válidas</b> (${pr.recebidas} recebidas · ${pr.emitidas} emitidas)${pr.desatualizada ? ' · <b style="color:#b45309">a lista de clientes mudou depois — faça o levantamento de novo</b>' : ''}` : 'Procurações ainda não lidas.'}
        ${m ? ` · Contador lido em ${m.empresas} empresa${m.empresas === 1 ? '' : 's'}` : ''}</small></div>
        <button class="ct-bt sec" id="ctImp" style="background:#fff;color:#1f2a5a;border:1.5px solid #d6dbe8" ${S.busy ? 'disabled' : ''}>${cl ? 'Trocar a lista de clientes' : 'Carregar a lista de clientes'}</button>
        <button class="ct-bt sec" id="ctLer" ${S.busy || !c.ok || !cl ? 'disabled' : ''}>${S.busy ? 'Trabalhando…' : 'Fazer levantamento'}</button></div>
      ${S.prog ? `<div class="ct-prog">${e(S.prog)}</div>` : ''}
      ${S.erro ? `<div class="ct-c" style="margin-bottom:12px"><div class="ct-er">${e(S.erro)}</div></div>` : ''}
      <div class="ct-k">${k('todas', lista().length, 'clientes na lista', '')}${k('sem_proc', conta('sem_proc'), 'sem procuração válida', 'r')}
        ${k('sem', conta('sem'), 'sem contador informado', 'r')}${k('nosso', conta('nosso'), 'com o contador do certificado', 'g')}
        ${k('outro', conta('outro'), 'com outro contador', 'w')}${k('outros', conta('outros'), 'não aparece / não lido', 'x')}${k('sem_ie', conta('sem_ie'), 'sem IE (não se aplica)', 'x')}</div>
      ${pr && (pr.sobra || []).length ? `<div class="ct-sb ${S.filtro === 'sobra' ? 'on' : ''}" data-f="sobra">ℹ ${pr.sobra.length} procuração(ões) válida(s) de quem não está na lista de clientes — ver</div>` : ''}
      <div class="ct-c">
        ${S.filtro === 'sem' && conta('sem') ? `<div class="ct-cad"><label><input type="checkbox" id="ctTodas" ${semSel === conta('sem') ? 'checked' : ''}> todas</label>
          <span>Data de início da escrituração</span><input id="ctData" value="${e(S.data)}" maxlength="10">
          <button class="ct-bt" id="ctCad" ${S.busy || !semSel || !c.ok ? 'disabled' : ''}>Cadastrar o contador em ${semSel} empresa${semSel === 1 ? '' : 's'}</button>
          <small>Só nas empresas com procuração válida e o CNPJ/CPF do contador vazio. A data só é preenchida se estiver vazia.</small></div>` : ''}
        ${S.confirmar ? `<div class="ct-conf">Vou cadastrar no Portal do Contribuinte da SEFIN, em <b>${semSel} empresa${semSel === 1 ? '' : 's'}</b>:<br>
          · CNPJ/CPF do Contador: <b>${e(c.nome || '')} · CPF ${e(c.mascara)}</b> (do certificado)<br>
          · Data de início da escrituração: <b>${e(S.data)}</b> (só onde estiver vazia)<br>
          Depois de salvar, o sistema abre cada empresa de novo e confere se ficou gravado.<br><br>
          <button class="ct-bt" id="ctSim">Confirmar e cadastrar</button><button class="ct-bt sec" id="ctNao" style="background:#5b6488">Cancelar</button></div>` : ''}
        ${S.ultimo ? `<div class="${S.ultimo.cadastrados === S.ultimo.resultado.length ? 'ct-ok' : 'ct-er'}">Cadastro concluído: ${S.ultimo.cadastrados} de ${S.ultimo.resultado.length} empresa(s) gravada(s) e conferida(s).
          ${S.ultimo.resultado.filter((r) => !r.ok).map((r) => `<br>IE ${e(r.ie)}: ${e(r.msg)}`).join('')}</div>` : ''}
        ${S.info ? `<div class="ct-ok">${e(S.info)}</div>` : ''}
        <div class="ct-scroll">${tabela()}</div></div>
      <div class="ct-foot">1º o sistema lê as procurações no SSO da SEFIN (Proc. Recebidas e Proc. Emitidas) e cruza com a lista de clientes: empresa pelo CNPJ (cada filial com o seu) ou pela IE; pessoa física pela IE ou pelo CPF.
        Só vale procuração "Válida", sem revogação ou renúncia e não vencida. 2º lê o contador na Alteração de contador só de quem tem procuração válida e IE. Empresa com outro contador nunca é alterada.
        O CPF do contador vem do certificado escolhido no Fisconforme e a lista de clientes fica só na nuvem — nada disso está no código do sistema. Passo a passo em "fisconforme_log.txt", na pasta de dados do FiscoCont+.</div></div>`;
    const $ = (s) => raiz.querySelector(s);
    if ($('#ctLer')) $('#ctLer').onclick = ler;
    if ($('#ctImp')) $('#ctImp').onclick = importar;
    raiz.querySelectorAll('[data-f]').forEach((b) => { b.onclick = () => { S.filtro = b.dataset.f; S.confirmar = false; desenha(); }; });
    raiz.querySelectorAll('input[data-ie]').forEach((b) => { b.onchange = () => { if (b.checked) S.sel.add(b.dataset.ie); else S.sel.delete(b.dataset.ie); S.confirmar = false; desenha(); }; });
    if ($('#ctTodas')) $('#ctTodas').onchange = (ev) => { lista().filter((x) => x.situacao === 'sem').forEach((x) => (ev.target.checked ? S.sel.add(ieDe(x)) : S.sel.delete(ieDe(x)))); S.confirmar = false; desenha(); };
    if ($('#ctData')) $('#ctData').onchange = (ev) => { S.data = ev.target.value.trim(); };
    if ($('#ctCad')) $('#ctCad').onclick = () => {
      S.data = ($('#ctData').value || '').trim();
      if (!/^\d{2}\/\d{2}\/\d{4}$/.test(S.data)) { S.erro = 'Data de início inválida: use DD/MM/AAAA.'; desenha(); return; }
      S.erro = ''; S.confirmar = true; desenha();
    };
    if ($('#ctNao')) $('#ctNao').onclick = () => { S.confirmar = false; desenha(); };
    if ($('#ctSim')) $('#ctSim').onclick = cadastrar;
  }

  async function carregar() {
    const r = await window.fiscocont.contador.dados();
    if (r.error) { S.erro = r.error; } else { S.dados = r; S.erro = ''; }
    desenha();
  }
  async function importar() {
    if (S.busy) return;
    S.erro = ''; S.info = '';
    const r = await window.fiscocont.contador.importar();
    if (!r || r.cancelado) return;
    if (r.error) S.erro = r.error; else S.info = `Lista carregada: ${r.total} clientes (${r.arquivo}). Agora faça o levantamento.`;
    S.sel = new Set(); S.ultimo = null;
    await carregar();
  }
  async function ler() {
    if (S.busy) return;
    S.busy = true; S.erro = ''; S.info = ''; S.ultimo = null; S.prog = 'Começando…'; desenha();
    const r = await window.fiscocont.contador.ler();
    S.busy = false; S.prog = '';
    if (r.error) S.erro = r.error;
    S.sel = new Set();
    await carregar();
  }
  async function cadastrar() {
    if (S.busy) return;
    const ies = [...new Set(lista().filter((x) => x.situacao === 'sem' && S.sel.has(ieDe(x))).map(ieDe))];
    S.busy = true; S.confirmar = false; S.erro = ''; S.info = ''; S.prog = 'Começando…'; desenha();
    const r = await window.fiscocont.contador.cadastrar({ ies, dataInicio: S.data });
    S.busy = false; S.prog = '';
    if (r.error) S.erro = r.error; else S.ultimo = r;
    S.sel = new Set();
    await carregar();
  }

  let ligado = false;
  window._ctEntrar = () => {
    if (!ligado && window.fiscocont && window.fiscocont.contador) {
      ligado = true;
      window.fiscocont.contador.onProgresso((d) => { if (d && d.fim) return; if (d && d.txt) { S.prog = d.txt; desenha(); } });
    }
    desenha();
    carregar();
  };
})();
