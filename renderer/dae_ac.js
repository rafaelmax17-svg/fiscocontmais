'use strict';
// Débitos e DAE · SEFAZ-AC — aba "Acre" dentro de Débitos e DARE. Consulta as empresas da lista "Selecione um contribuinte"
// do Sefaz Online do Acre e gera o DAE e a Relação Analítica de cada débito na pasta do cliente (mês do vencimento).
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = (s) => { const v = parseFloat(String(s || '').replace(/\./g, '').replace(',', '.')); return isNaN(v) ? 0 : v; };
  const brl = (v) => (Number(v) || 0).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
  const fmtCnpj = (c) => String(c || '').replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5');
  const dt = (br) => { const m = String(br || '').match(/(\d{2})\/(\d{2})\/(\d{4})/); return m ? new Date(+m[3], +m[2] - 1, +m[1]) : null; };
  const qdo = (iso) => { const d = iso ? new Date(iso) : null; if (!d || isNaN(d)) return ''; const p = (n) => String(n).padStart(2, '0');
    return `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} às ${p(d.getHours())}:${p(d.getMinutes())}`; };
  const A = { est: null, prog: '', rodando: false, mostrar: false, form: false };
  const api = () => window.fiscocont && window.fiscocont.daeac;

  function trocaUf(uf) {
    document.querySelectorAll('#drUf button').forEach((b) => b.classList.toggle('on', b.dataset.uf === uf));
    $('#drRaiz').hidden = uf !== 'ro';
    $('#acRaiz').hidden = uf !== 'ac';
    if (uf === 'ac') carregar();
  }
  async function diag() {
    const r = await api().diag();
    if (!r || r.error) { toast((r && r.error) || 'Sem diagnóstico.', true); return; }
    let m = document.getElementById('acDiagBox');
    if (!m) { m = document.createElement('div'); m.id = 'acDiagBox'; m.className = 'ac-diag'; document.body.appendChild(m); }
    m.innerHTML = `<div class="ac-diag-in"><h3>Diagnóstico da consulta SEFAZ-AC</h3>
      <p>Clique em <b>Copiar tudo</b> e cole na conversa com quem está ajustando o robô. ${r.print ? 'O print da tela do erro está na pasta (dae_ac_falha.png).' : ''}</p>
      <textarea readonly>${e(r.log)}</textarea>
      <div class="ac-diag-bt"><button class="act" id="acDiagCopiar">Copiar tudo</button><button class="act inv-export" id="acDiagPasta">Abrir a pasta dos arquivos</button><button class="act inv-export" id="acDiagFechar">Fechar</button></div></div>`;
    m.hidden = false;
    m.querySelector('#acDiagCopiar').onclick = async () => { try { await navigator.clipboard.writeText(r.log); toast('Diagnóstico copiado.'); } catch (_) { m.querySelector('textarea').select(); document.execCommand('copy'); toast('Diagnóstico copiado.'); } };
    m.querySelector('#acDiagPasta').onclick = () => api().pastaDiag();
    m.querySelector('#acDiagFechar').onclick = () => { m.hidden = true; };
  }

  async function carregar() {
    if (!api()) return;
    const r = await api().estado();
    if (!r || r.error) { $('#acRaiz').innerHTML = `<div class="lic-empty">${e((r && r.error) || 'Não consegui abrir.')}</div>`; return; }
    A.est = r;
    desenha();
  }
  function desenha() {
    const r = A.est || {};
    const d = r.dados || null;
    const emps = (d && d.empresas) || [];
    const hoje = new Date(); hoje.setHours(0, 0, 0, 0);
    let nDeb = 0, tot = 0, venc = 0, totVenc = 0;
    emps.forEach((x) => (x.debitos || []).forEach((y) => { nDeb++; const v = num(y.saldo); tot += v; const dv = dt(y.venc); if (dv && dv < hoje) { venc++; totVenc += v; } }));
    const ocup = A.rodando || r.auto || r.ocupado;
    const login = r.configurado
      ? `<span class="ac-ok">✓ Login do portal cadastrado</span> <small>${e(r.loginMascara)}${r.atualizadoEm ? ' · ' + e(qdo(r.atualizadoEm)) : ''}${r.atualizadoPor ? ' por ' + e(r.atualizadoPor) : ''}</small>`
      : `<span class="ac-no">O Admin ainda não cadastrou o login do portal da SEFAZ-AC.</span>`;
    const form = r.admin && A.form ? `<div class="ac-form"><label>Login (CPF)<input id="acLogin" class="adm-input" autocomplete="off" inputmode="numeric"></label>
      <label>Senha<input id="acSenha" class="adm-input" type="password" autocomplete="new-password"></label>
      <button class="act inv-export" id="acSalvaLogin">Salvar</button><button class="act inv-export" id="acCancLogin">Cancelar</button>
      <small>Só o Admin vê e altera. A equipe usa o login sem ver a senha.</small></div>` : '';
    const linhasEmp = emps.map((x) => {
      const debs = x.debitos || [];
      const st = x.erro ? `<span class="ac-err">${e(x.erro)}</span>` : debs.length ? `${debs.length} débito(s) em aberto` : '<span class="ac-ok">sem débitos em aberto</span>';
      const rows = debs.map((y) => {
        const dv = dt(y.venc); const vencido = dv && dv < hoje;
        const arqs = [y.arquivos && y.arquivos.dae ? `<a href="#" data-abrir="${e(y.arquivos.dae)}">DAE</a>` : '', y.arquivos && y.arquivos.extrato ? `<a href="#" data-abrir="${e(y.arquivos.extrato)}">Extrato</a>` : ''].filter(Boolean).join(' · ');
        return `<tr class="${vencido ? 'ac-venc' : ''}"><td>${e(y.doc)}</td><td>${e(y.processo)}</td><td>${e(y.venc)}${vencido ? ' <em>vencido</em>' : ''}</td>
          <td>${e(y.tipo)}${y.novo ? ' <em class="ac-novo">novo</em>' : ''}<small>${e(y.hist)}</small></td><td class="r">${e(y.principal)}</td><td class="r"><b>${e(y.saldo)}</b></td>
          <td>${arqs || '—'}${y.erro ? `<small class="ac-err">${e(y.erro)}</small>` : ''}</td>
          <td><button class="act inv-export ac-ger" data-ie="${e(x.ie)}" data-doc="${e(y.doc)}" ${ocup || !r.configurado ? 'disabled' : ''}>Gerar DAE e extrato</button></td></tr>`;
      }).join('');
      return `<section class="ac-emp"><div class="ac-eh"><div><b>${e(x.razao)}</b><small>IE ${e(x.ie)}${x.cnpj ? ' · CNPJ ' + e(fmtCnpj(x.cnpj)) : ''}${x.situacao ? ' · ' + e(x.situacao) : ''}</small></div>
        <div class="ac-es">${st}${debs.length ? ` <button class="act inv-export ac-ger" data-ie="${e(x.ie)}" data-doc="*" ${ocup || !r.configurado ? 'disabled' : ''}>Gerar todos desta empresa</button>` : ''}</div></div>
        ${debs.length ? `<table><thead><tr><th>Nº Documento</th><th>Processo</th><th>Vencimento</th><th>Tipo</th><th class="r">Principal</th><th class="r">Saldo atual</th><th>Arquivos</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : ''}</section>`;
    }).join('');
    $('#acRaiz').innerHTML = `
      <div class="ac-top"><div class="ac-tit"><img class="ac-brasao" src="img/brasao-ac.png" alt=""><div><h2>Débitos e DAE · SEFAZ-AC</h2><p>Sefaz Online do Acre · DAE e Relação Analítica salvos na pasta do cliente › Relatórios › ano › mês do vencimento</p>
        <span class="ac-autotag" title="Todos os dias às ${e((r.horarios || []).join(' e '))}"><i></i>CONSULTA AUTOMATIZADA</span></div></div>
        <div class="ac-acts">${r.admin ? `<button class="act inv-export" id="acDiag">Diagnóstico</button> <label class="ac-ck" title="Só para o Admin conferir o robô: a equipe nunca vê a tela do portal"><input type="checkbox" id="acMostrar" ${A.mostrar ? 'checked' : ''}> Mostrar a janela do portal (Admin)</label>` : ''}
          <button class="act inv-export" id="acConsultar" ${ocup || !r.configurado ? 'disabled' : ''}>Consultar débitos</button>
          <button class="act adm-go" id="acGerarTudo" ${ocup || !r.configurado || !nDeb ? 'disabled' : ''}>Gerar todos os DAEs e extratos</button></div></div>
      ${r.admin ? `<div class="ac-login">${login} <button class="act inv-export" id="acEditLogin">${r.configurado ? 'Alterar login do portal' : 'Cadastrar login do portal'}</button>
        <small class="ac-agd">Consulta automática todos os dias às ${e((r.horarios || []).join(' e '))} · próxima ${e(r.proximo || '')}</small></div>${form}`
        : (!r.configurado ? `<div class="ac-login"><span class="ac-no">A consulta do Acre ainda não foi liberada pelo Admin.</span></div>` : '')}
      <div class="ac-prog" id="acProg" ${A.prog ? '' : 'hidden'}><i></i><span>${e(A.prog)}</span></div>
      ${d ? `<div class="ac-kp"><div><small>Empresas consultadas</small><b>${emps.length}</b></div><div><small>Débitos em aberto</small><b>${nDeb}</b></div>
        <div><small>Total em aberto</small><b>${brl(tot)}</b></div><div class="${venc ? 'ac-kv' : ''}"><small>Vencidos</small><b>${venc} · ${brl(totVenc)}</b></div></div>
        <p class="ac-qdo">${d.auto ? `Consulta automática de ${e(qdo(d.quando))}` : `Consulta de ${e(qdo(d.quando))}${d.por ? ' por ' + e(d.por) : ''}`}</p>${linhasEmp}`
        : `<div class="lic-empty">Nenhuma consulta ainda. A consulta automática roda às ${e((r.horarios || []).join(' e '))}, ou clique em "Consultar débitos".</div>`}`;
    liga();
  }
  async function rodar(opc, msg) {
    A.rodando = true; A.prog = msg; desenha();
    const r = await api().executar({ ...opc, mostrar: A.mostrar });
    A.rodando = false; A.prog = '';
    if (!r || r.error) { toast((r && r.error) || 'Falha na consulta.', true); await carregar(); if (A.est && A.est.admin) diag(); return; }
    await carregar();
    const emps = (r.dados && r.dados.empresas) || [];
    const err = emps.filter((x) => x.erro).length;
    toast(err ? `Concluído com ${err} empresa(s) com erro: veja na lista.` : 'Concluído.', !!err);
  }
  function liga() {
    const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
    on('#acMostrar', 'change', (ev) => { A.mostrar = ev.target.checked; });
    on('#acDiag', 'click', diag);
    on('#acEditLogin', 'click', () => { A.form = !A.form; desenha(); });
    on('#acCancLogin', 'click', () => { A.form = false; desenha(); });
    on('#acSalvaLogin', 'click', async () => {
      const r = await api().salvarLogin({ login: $('#acLogin').value, senha: $('#acSenha').value });
      if (!r || r.error) { toast((r && r.error) || 'Não salvou.', true); return; }
      A.form = false; toast('Login do portal salvo.'); carregar();
    });
    on('#acConsultar', 'click', () => rodar({}, 'Consultando o Sefaz Online do Acre…'));
    on('#acGerarTudo', 'click', () => {
      const emps = ((A.est && A.est.dados && A.est.dados.empresas) || []).filter((x) => (x.debitos || []).length);
      rodar({ gerar: emps.map((x) => ({ ie: x.ie, doc: '*' })) }, 'Gerando os DAEs e extratos…');
    });
    document.querySelectorAll('#acRaiz .ac-ger').forEach((b) => b.addEventListener('click', () => rodar({ gerar: [{ ie: b.dataset.ie, doc: b.dataset.doc }] }, 'Gerando o DAE e o extrato…')));
    document.querySelectorAll('#acRaiz [data-abrir]').forEach((a) => a.addEventListener('click', (ev) => { ev.preventDefault(); api().abrir(a.dataset.abrir); }));
  }
  function init() {
    if (!api() || !$('#drUf')) return;
    document.querySelectorAll('#drUf button').forEach((b) => b.addEventListener('click', () => trocaUf(b.dataset.uf)));
    if (Date.now() > Date.parse('2027-01-05T23:59:59')) document.querySelectorAll('#drUf .dl-novo').forEach((x) => x.remove());
    api().onProgresso((p) => { A.prog = p.fim ? '' : (p.txt || ''); const el = $('#acProg'); if (el) { el.hidden = !A.prog; el.querySelector('span').textContent = A.prog; } });
    if (api().onAuto) api().onAuto((x) => {
      const aberta = !$('#acRaiz').hidden;
      if (x.inicio) { A.prog = 'Consulta automática do Acre em andamento…'; if (aberta) carregar(); return; }
      A.prog = '';
      if (aberta) carregar();
      if (x.novos) toast(`Acre: ${x.novos} débito(s) novo(s) na consulta automática.`);
    });
    api().onEmpresa((x) => {
      if (!A.est) return;
      const d = A.est.dados || (A.est.dados = { quando: new Date().toISOString(), empresas: [] });
      const i = d.empresas.findIndex((y) => y.ie === x.ie);
      if (i >= 0) d.empresas[i] = x; else d.empresas.push(x);
      desenha();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
