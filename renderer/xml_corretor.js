'use strict';
// Corretor de XMLs (Notas e documentos · só com liberação do Admin): completa o endereço do cliente que veio sem endereço
// (NFS-e nacional e NF-e) com o município, a UF e o CEP do emitente, para o Domínio importar. Grava cópia; o original não muda.
(function () {
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const S = { origem: null, busy: false, prog: '', res: null, erro: '' };

  function css() {
    if (document.getElementById('xcCss')) return;
    const st = document.createElement('style');
    st.id = 'xcCss';
    st.textContent = `
.xc{padding:22px 26px;max-width:1180px;color:#1f2a5a}
.xc-hd{display:flex;align-items:center;gap:14px;margin-bottom:14px}.xc-hd img{width:58px;height:58px;border-radius:14px}
.xc-hd h2{margin:0;font-size:21px}.xc-hd .sub{font-size:12.5px;color:#7a83a6}
.xc-card{background:#fff;border-radius:14px;padding:14px 18px;box-shadow:0 6px 18px #1f2a5a0d;margin-bottom:12px;font-size:13px;line-height:1.55}
.xc-card ul{margin:6px 0 0 18px;padding:0}.xc-card li{margin:2px 0}
.xc-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.xc-bt{border:0;cursor:pointer;background:linear-gradient(135deg,#1d5fb8,#3d8bea);color:#fff;border-radius:10px;padding:10px 18px;font-weight:700;font-size:13px}
.xc-bt.sec{background:#1f2a5a}.xc-bt.lt{background:#eef2ff;color:#1f2a5a}.xc-bt:disabled{opacity:.5;cursor:default}
.xc-orig{flex:1;min-width:240px;font-size:12.5px;color:#5b6488;word-break:break-all}
.xc-k{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:12px}
.xc-kc{background:#fff;border-radius:14px;padding:12px 14px;box-shadow:0 6px 18px #1f2a5a0d}
.xc-kc .n{font-size:22px;font-weight:800}.xc-kc .l{font-size:11.5px;color:#7a83a6}
.xc-kc.g .n{color:#0a8a5f}.xc-kc.w .n{color:#b45309}.xc-kc.x .n{color:#7a83a6}
.xc-c{background:#fff;border-radius:16px;box-shadow:0 8px 22px #1f2a5a0d;overflow:hidden;margin-bottom:12px}
.xc-c h3{margin:0;font-size:13.5px;padding:12px 16px;border-bottom:1px solid #f0f2f7}
.xc table{width:100%;border-collapse:collapse;font-size:12.5px}.xc th{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#8a92b2;padding:9px 10px;background:#f7f9fd}
.xc td{padding:9px 10px;border-top:1px solid #f0f2f7;vertical-align:top}.xc small{color:#8a92b2}
.xc-scroll{max-height:460px;overflow:auto}.xc-ok{padding:12px 16px;background:#e7f8f1;color:#0a6b4a;font-size:12.5px;line-height:1.5}
.xc-er{padding:10px 16px;background:#fdecea;color:#b42318;font-size:12.5px;border-radius:10px;margin-bottom:12px}
.xc-av{padding:10px 16px;background:#fff7e6;color:#7a4a00;font-size:12px;border-radius:10px;margin-bottom:12px;line-height:1.5}
.xc-prog{font-size:12.5px;color:#3d55c4;margin:0 0 10px 2px}`;
    document.head.appendChild(st);
  }

  function tabela(itens, col) {
    return `<div class="xc-scroll"><table><tr><th>Nota</th><th>Emitente</th><th>Cliente</th><th>${col}</th></tr>${itens.map((x) => `<tr>
      <td><b>${e(x.tipo)} ${e(x.numero)}</b><br><small>${e(x.arquivo)}</small></td>
      <td>${e(x.emitente)}<br><small>${e(x.emitenteDoc)}</small></td>
      <td>${e(x.cliente)}<br><small>${e(x.clienteDoc)}</small></td>
      <td>${e(x.incluido || x.motivo)}</td></tr>`).join('')}</table></div>`;
  }

  function desenha() {
    const raiz = document.getElementById('xcRaiz');
    if (!raiz) return;
    const r = S.res;
    const orig = S.origem ? (S.origem.pasta ? `Pasta: <b>${e(S.origem.pasta)}</b> (com as subpastas)` : `<b>${S.origem.arquivos.length}</b> arquivo(s) escolhido(s)`) : 'Nenhuma pasta escolhida.';
    raiz.innerHTML = `<div class="xc">
      <div class="xc-hd"><img src="img/menu/m-fiscal-xmlcorr.png" alt=""><div><h2>Corretor de XMLs</h2>
        <div class="sub">Completa o endereço do cliente que veio sem endereço no XML, para o Domínio importar a nota.</div></div></div>
      <div class="xc-card"><b>O que é corrigido</b><ul>
        <li><b>NFS-e (padrão nacional):</b> tomador sem endereço.</li>
        <li><b>NF-e (modelo 55):</b> destinatário sem endereço ou sem UF/município.</li>
        <li>O endereço incluído usa o <b>município, a UF e o CEP do emitente</b>; rua "NAO INFORMADO", número "S/N" e bairro "NAO INFORMADO".</li>
        <li>Cliente do exterior e NFC-e não são alterados.</li></ul>
        <div style="margin-top:8px;color:#5b6488;font-size:12px">Os XMLs originais <b>não são alterados</b>: as cópias corrigidas vão para a subpasta <b>XML corrigidos (importar no Dominio)</b>, com um relatório (planilha CSV) do que mudou em cada nota. A assinatura digital da cópia deixa de valer — use a cópia só para importar no Domínio.</div></div>
      <div class="xc-card xc-bar">
        <button class="xc-bt lt" id="xcPasta" ${S.busy ? 'disabled' : ''}>Escolher pasta</button>
        <button class="xc-bt lt" id="xcArqs" ${S.busy ? 'disabled' : ''}>Escolher arquivos</button>
        <div class="xc-orig">${orig}</div>
        <button class="xc-bt" id="xcIr" ${S.busy || !S.origem ? 'disabled' : ''}>Corrigir XMLs</button>
      </div>
      ${S.busy ? `<div class="xc-prog">${e(S.prog || 'Lendo os XMLs…')}</div>` : ''}
      ${S.erro ? `<div class="xc-er">${e(S.erro)}</div>` : ''}
      ${r ? `<div class="xc-k">
        <div class="xc-kc"><div class="n">${r.lidos}</div><div class="l">XMLs lidos</div></div>
        <div class="xc-kc g"><div class="n">${r.corrigidos.length}</div><div class="l">corrigidos (cópia gravada)</div></div>
        <div class="xc-kc x"><div class="n">${r.ok}</div><div class="l">já estavam completos</div></div>
        <div class="xc-kc w"><div class="n">${r.atencao.length + r.erros.length}</div><div class="l">não corrigidos — conferir</div></div></div>
        ${r.ignorados ? `<div class="xc-av">${r.ignorados} arquivo(s) fora da correção (NFC-e, eventos ou XML que não é NF-e nem NFS-e nacional).</div>` : ''}
        ${r.corrigidos.length ? `<div class="xc-c"><div class="xc-ok">As cópias corrigidas estão em <b>${e(r.saida)}</b>. Importe no Domínio os XMLs dessa pasta; as demais notas não precisaram de correção.
          <div style="margin-top:8px"><button class="xc-bt sec" id="xcAbrir">Abrir pasta dos corrigidos</button></div></div>
          <h3>Corrigidos (${r.corrigidos.length})</h3>${tabela(r.corrigidos, 'O que foi incluído')}</div>` : (r.lidos ? '<div class="xc-av">Nenhum XML precisou de correção.</div>' : '')}
        ${r.atencao.length || r.erros.length ? `<div class="xc-c"><h3>Não corrigidos — conferir (${r.atencao.length + r.erros.length})</h3>${tabela([...r.atencao, ...r.erros], 'Motivo')}</div>` : ''}` : ''}
    </div>`;
    const on = (id, fn) => { const b = document.getElementById(id); if (b) b.addEventListener('click', fn); };
    on('xcPasta', () => escolher('pasta'));
    on('xcArqs', () => escolher('arquivos'));
    on('xcIr', corrigir);
    on('xcAbrir', async () => { const x = await window.fiscocont.xmlcorr.abrir(S.res.saida); if (x && x.error) { S.erro = x.error; desenha(); } });
  }

  async function escolher(modo) {
    const r = await window.fiscocont.xmlcorr.escolher(modo);
    if (!r || r.error) { S.erro = (r && r.error) || 'Não consegui abrir a escolha.'; desenha(); return; }
    if (r.cancelado) return;
    S.origem = r.pasta ? { pasta: r.pasta } : { arquivos: r.arquivos };
    S.res = null; S.erro = '';
    desenha();
  }

  async function corrigir() {
    if (!S.origem || S.busy) return;
    S.busy = true; S.erro = ''; S.res = null; S.prog = 'Lendo os XMLs…';
    desenha();
    const off = window.fiscocont.xmlcorr.onProgresso((p) => { S.prog = `Conferindo ${p.i} de ${p.total} XMLs…`; const el = document.querySelector('.xc-prog'); if (el) el.textContent = S.prog; });
    try {
      const r = await window.fiscocont.xmlcorr.corrigir(S.origem);
      if (!r || r.error) S.erro = (r && r.error) || 'Falha ao corrigir.';
      else S.res = r;
    } catch (err) { S.erro = String(err.message || err); }
    off();
    S.busy = false;
    desenha();
  }

  window._xcEntrar = () => { css(); desenha(); };
}());
