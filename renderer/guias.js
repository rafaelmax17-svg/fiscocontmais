'use strict';
// Guias de Consulta (Análises e Apurações) — Reforma Tributária (LC 214/2025 artigo por artigo, com a LC 227/2026),
// CFOP (619 códigos da tabela oficial) e Rejeições da NF-e/NFC-e. Só aparece para quem o Admin liberar (data-liberar).
// Os dados vêm de renderer/guias/*.json (gerados por tools/gerar_guias.py). Exporta PDF (A4) e HTML animado.
(function () {
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const N = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const S = { aba: 'lc', dados: {}, q: '', filtro: 'todos', cat: '', sel: { lc: 'Art. 1', cfop: '5.102', rej: 518 }, carregando: false, msg: '' };

  // ------------------------------------------------------------------ estilos (os mesmos vão para o PDF/HTML)
  const CSS_FICHA = `
.gx-f{background:#fff;border-radius:18px;overflow:hidden;box-shadow:0 2px 10px rgba(20,30,70,.08);margin-bottom:18px;color:#1f2a44;font-family:'Segoe UI',Inter,Arial,sans-serif}
.gx-hd{background:linear-gradient(120deg,#1f2a5a,#2f4fd6);color:#fff;padding:18px 22px;position:relative;overflow:hidden}
.gx-hd.lc{background:linear-gradient(120deg,#0f3d3e,#0f766e)}.gx-hd.rj{background:linear-gradient(120deg,#5a1f2a,#c2410c)}
.gx-hd .c{font-size:32px;font-weight:800;line-height:1.1}.gx-hd .t{font-size:14px;line-height:1.45;opacity:.96;margin-top:4px}
.gx-hd .bg{position:absolute;right:-6px;top:-16px;font-size:110px;font-weight:900;color:rgba(255,255,255,.07);white-space:nowrap}
.gx-tg{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}.gx-tg span{font-size:11px;background:rgba(255,255,255,.17);padding:3px 10px;border-radius:12px}
.gx-bd{padding:14px 16px 16px;display:grid;grid-template-columns:1fr 1fr;gap:11px}
.gx-b{border-radius:13px;padding:12px 14px;font-size:13.5px;line-height:1.55;background:#f6f8fc}.gx-b h4{margin:0 0 6px;font-size:11px;letter-spacing:.08em;display:flex;gap:7px;align-items:center}
.gx-b ul{margin:0;padding-left:18px}.gx-w{grid-column:span 2}
.gx-sp h4{color:#2f4fd6}.gx-ok{background:#f0fdf4}.gx-ok h4{color:#15803d}.gx-no{background:#fef2f2}.gx-no h4{color:#b91c1c}
.gx-ex{background:#fff7ed}.gx-ex h4{color:#9a3412}.gx-of{background:#f8fafc;border:1px dashed #d6dbe8}.gx-of h4{color:#475569}.gx-gl{background:#fafafa;font-size:12px;color:#475569}.gx-gl h4{color:#64748b}.gx-gl div{margin:2px 0}
.gx-rl h4{color:#1f2a5a}.gx-rel{display:flex;flex-wrap:wrap;gap:7px}
.gx-go{font-weight:800;color:#1f2a5a;background:#e8ecf6;border-radius:6px;padding:1px 6px;cursor:pointer;text-decoration:none;white-space:nowrap}
.gx-go:hover{background:#c7d2fe}
.gx-lei{font-size:13.5px;line-height:1.6}.gx-lei .cap{margin-bottom:6px}.gx-lei .d{margin:3px 0}
.gx-lei .par{margin-top:8px}.gx-lei .inc{padding-left:18px}.gx-lei .ali{padding-left:36px}.gx-lei .ite{padding-left:54px}
.gx-lei b.r{color:#0f766e}.gx-lei .rv{color:#94a3b8;font-style:italic}
.gx-up{display:inline-block;font-size:10px;font-weight:700;background:#ccfbf1;color:#115e59;border-radius:6px;padding:0 6px;margin-left:6px;vertical-align:1px}
.gx-ctx{font-size:11.5px;color:#64748b;margin-bottom:8px;line-height:1.5}
.gx-cmp{background:#fff;border-radius:18px;padding:16px 18px;box-shadow:0 2px 10px rgba(20,30,70,.08);margin-bottom:16px;font-family:'Segoe UI',Inter,Arial,sans-serif}
.gx-cmp h3{margin:0;font-size:20px;color:#1f2a5a}.gx-cmp .s{font-size:13px;color:#6b7393;margin:2px 0 12px}
.gx-cols{display:grid;gap:10px}.gx-cols div{border-radius:12px;padding:12px;font-size:13px;line-height:1.5;background:#f6f8fc;border:1.5px solid transparent}
.gx-cols b{display:block;font-size:21px;color:#2f4fd6;margin-bottom:3px}.gx-k{margin-top:12px;background:#eef2ff;border-radius:12px;padding:11px 13px;font-size:13px;line-height:1.5}
.gx-fonte{font-size:11px;color:#64748b;margin-top:6px}`;

  function css() {
    if (document.getElementById('gxCss')) return;
    const st = document.createElement('style');
    st.id = 'gxCss';
    st.textContent = CSS_FICHA + `
.gx{padding:20px 24px;color:#1f2a44}.gx *{box-sizing:border-box}
.gx-top{display:flex;align-items:center;gap:14px;margin-bottom:12px}.gx-top .ic{width:48px;height:48px;border-radius:13px;background:linear-gradient(135deg,#2f4fd6,#0f766e);display:grid;place-items:center;color:#fff;font-weight:800;font-size:20px}
.gx-top h2{margin:0;font-size:21px}.gx-top .sub{font-size:12.5px;color:#6b7393}
.gx-abas{display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap}.gx-aba{border:0;cursor:pointer;font-size:13.5px;padding:9px 16px;border-radius:11px;background:#fff;color:#46507a;box-shadow:0 1px 2px rgba(20,30,70,.08)}
.gx-aba.on{background:#1f2a5a;color:#fff;font-weight:700}.gx-aba small{opacity:.75;margin-left:6px}
.gx-lay{display:grid;grid-template-columns:340px 1fr;gap:18px;align-items:start}
.gx-side{background:#fff;border-radius:16px;padding:12px;box-shadow:0 1px 3px rgba(20,30,70,.08);position:sticky;top:10px;max-height:calc(100vh - 150px);display:flex;flex-direction:column}
.gx-side input,.gx-side select{width:100%;border:1.5px solid #d6dbe8;border-radius:10px;padding:9px 12px;font-size:13.5px;margin-bottom:8px;outline:none;background:#fff}
.gx-chips{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:8px}.gx-chip{border:0;cursor:pointer;font-size:11.5px;padding:4px 10px;border-radius:20px;background:#eef1f7;color:#46507a}.gx-chip.on{background:#1f2a5a;color:#fff}
.gx-list{overflow:auto;flex:1}.gx-li{display:flex;gap:9px;padding:7px 8px;border-radius:9px;cursor:pointer;font-size:12px;line-height:1.3;color:#46507a}
.gx-li b{color:#2f4fd6;min-width:52px;font-size:12.5px}.gx-li:hover{background:#f1f4fb}.gx-li.on{background:#eef2ff;outline:1.5px solid #c7d2fe}
.gx-li span{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.gx-gt{font-size:10.5px;font-weight:800;color:#8a92ad;letter-spacing:.05em;margin:10px 4px 3px;text-transform:uppercase}
.gx-cnt{font-size:11.5px;color:#8a92ad;margin:0 2px 6px}
.gx-acts{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;align-items:center}
.gx-bt{border:0;cursor:pointer;background:#1f2a5a;color:#fff;border-radius:10px;padding:9px 14px;font-weight:700;font-size:12.5px}.gx-bt.s{background:#fff;color:#1f2a5a;border:1.5px solid #c7d2fe}
.gx-acts select{border:1.5px solid #d6dbe8;border-radius:10px;padding:8px 10px;font-size:12.5px}
.gx-msg{font-size:12.5px;color:#0f766e}.gx-vz{padding:30px;text-align:center;color:#8a92ad;font-size:13px}`;
    document.head.appendChild(st);
  }

  // ------------------------------------------------------------------ dados
  async function carrega(aba) {
    if (S.dados[aba]) return S.dados[aba];
    const arq = { lc: 'guias/lc214.json', cfop: 'guias/cfop.json', rej: 'guias/rejeicoes.json' }[aba];
    const r = await fetch(arq);
    S.dados[aba] = await r.json();
    return S.dados[aba];
  }
  const lista = () => {
    const d = S.dados[S.aba];
    if (!d) return [];
    return S.aba === 'lc' ? d.arts : S.aba === 'cfop' ? d.cfop : d.rej;
  };
  const chave = (it) => (S.aba === 'lc' ? it.nome : S.aba === 'cfop' ? it.c : it.cod);

  function filtra() {
    const q = N(S.q.trim());
    return lista().filter((it) => {
      if (S.aba === 'cfop') {
        const f = S.filtro;
        if (f === 'ent' && it.tipo !== 'Entrada') return false;
        if (f === 'sai' && it.tipo !== 'Saída') return false;
        if (f === 'int' && !/Dentro/.test(it.onde)) return false;
        if (f === 'ies' && !/outro estado/i.test(it.onde)) return false;
        if (f === 'ext' && !/exterior/i.test(it.onde)) return false;
        if (f === 'dev' && !it.ind.includes('devol')) return false;
        if (f === 'conf') return false;
        if (!q) return true;
        return N(`${it.c} ${it.c.replace('.', '')} ${it.tit} ${it.nota} ${it.s} ${it.e}`).includes(q);
      }
      if (S.aba === 'rej') {
        if (S.cat && it.cat !== S.cat) return false;
        if (S.filtro === 'comp' && !it.completa) return false;
        if (!q) return true;
        return N(`${it.cod} ${it.msg} ${it.sig || ''} ${(it.regras || []).map((r) => r[0]).join(' ')}`).includes(q);
      }
      if (S.filtro === 'lc227' && !it.lc227) return false;
      if (!q) return true;
      const num = q.match(/^(?:art\.?\s*)?(\d+)(-[a-z])?$/);
      if (num) return String(it.n) === num[1] && (!num[2] || N(it.nome).endsWith(num[2]));
      return N(`${it.nome} ${it.caput} ${it.p.map((p) => p[2]).join(' ')} ${it.ctx.join(' ')}`).includes(q);
    });
  }

  // ------------------------------------------------------------------ fichas (HTML reaproveitado no PDF/HTML)
  const go = (tipo, v, txt) => `<a class="gx-go" data-go="${tipo}:${esc(v)}" href="#${tipo}-${esc(String(v).replace(/[^\w]/g, ''))}">${esc(txt || v)}</a>`;
  const ligaCfop = (t) => esc(t).replace(/\b([1-35-7]\.\d{3})\b/g, (m) => go('cfop', m));
  const ligaArt = (t) => esc(t).replace(/\b(arts?\.\s*)(\d{1,3})(?![\d.,]*\s*(?:da|do)\s+(?:Constitui|Lei|Decreto|Emenda|Código))/g, (m, a, n) => (+n >= 1 && +n <= 544 ? `${a}${go('art', 'Art. ' + n, n)}` : m));

  function fichaCfop(it) {
    const nao = it.n.map(([sit, cs]) => `<li>${esc(sit)} → ${cs.map((c) => go('cfop', c)).join(' ou ')}</li>`).join('');
    return `<article class="gx-f" id="cfop-${it.c.replace('.', '')}"><div class="gx-hd"><div class="bg">${it.c}</div><div class="c">CFOP ${it.c}</div><div class="t">${esc(it.tit)}</div>
<div class="gx-tg"><span>${it.tipo}</span><span>${it.onde}</span><span>${it.grupo} · ${esc(it.grupoNome)}</span>${it.ind.includes('devol') ? '<span>Devolução</span>' : ''}${it.ind.includes('retor') ? '<span>Retorno</span>' : ''}${it.ind.includes('remes') ? '<span>Remessa</span>' : ''}${it.ibscbs ? '<span>Permitido ao contribuinte só de IBS/CBS</span>' : ''}</div></div>
<div class="gx-bd"><div class="gx-b gx-sp gx-w gx-an"><h4>💬 EM PALAVRAS SIMPLES</h4>${esc(it.s)}</div>
<div class="gx-b gx-ok gx-an"><h4>✔ QUANDO USAR</h4><ul>${it.u.map((u) => `<li>${ligaCfop(u)}</li>`).join('')}</ul></div>
<div class="gx-b gx-no gx-an"><h4>✖ QUANDO NÃO USAR — E QUAL É O CERTO</h4><ul>${nao || '<li>Não há código parecido para confundir.</li>'}</ul></div>
<div class="gx-b gx-ex gx-w gx-an"><h4>📦 EXEMPLO PRÁTICO</h4>${ligaCfop(it.e)}</div>
${it.p && it.p.length ? `<div class="gx-b gx-w gx-an" style="background:#f0f9ff;border-color:#bae6fd"><h4 style="color:#075985">🧾 NA PRÁTICA — ICMS, ESTOQUE E FINANCEIRO</h4><ul>${it.p.map((x) => `<li>${ligaCfop(x)}</li>`).join('')}</ul></div>` : ''}
<div class="gx-b gx-of gx-w gx-an"><h4>📜 NOTA EXPLICATIVA OFICIAL</h4>${ligaCfop(it.nota)}</div>
${it.gl && it.gl.length ? `<div class="gx-b gx-w gx-an gx-gl"><h4>🔤 SIGLAS DESTA FICHA</h4>${it.gl.map(([s, d]) => `<div><b>${esc(s)}</b> — ${esc(d)}</div>`).join('')}</div>` : ''}
${it.rel.length ? `<div class="gx-b gx-rl gx-w gx-an"><h4>⇄ CFOPs RELACIONADOS</h4><div class="gx-rel">${it.rel.map((c) => go('cfop', c)).join('')}</div></div>` : ''}</div></article>`;
  }

  function fichaRej(it) {
    const tipo = it.efeito === 'denegacao' ? 'Uso denegado' : it.efeito === 'alerta' ? 'Alerta' : 'Rejeição';
    return `<article class="gx-f" id="rej-${it.cod}"><div class="gx-hd rj"><div class="bg">${it.cod}</div><div class="c">${tipo} ${it.cod}</div><div class="t">${esc(it.msg.replace(/^(Rejeição|Uso Denegado|Alerta):\s*/i, ''))}</div>
<div class="gx-tg"><span>${esc(it.cat)}</span><span>${it.mod.map((m) => (m === '55' ? 'NF-e' : m === '65' ? 'NFC-e' : m)).join(' e ')}</span></div></div>
<div class="gx-bd">${it.sig ? `<div class="gx-b gx-sp gx-w gx-an"><h4>💬 O QUE SIGNIFICA</h4>${ligaCfop(it.sig)}</div>` : ''}
<div class="gx-b gx-no gx-an"><h4>🔎 POR QUE ACONTECE</h4><ul>${it.causas.map((c) => `<li>${ligaCfop(c)}</li>`).join('')}</ul></div>
<div class="gx-b gx-ok gx-an"><h4>🛠 COMO CORRIGIR</h4><ul>${it.corr.map((c) => `<li>${ligaCfop(c)}</li>`).join('')}</ul></div>
${it.evitar ? `<div class="gx-b gx-ex gx-w gx-an"><h4>🛡 COMO EVITAR</h4>${ligaCfop(it.evitar)}</div>` : ''}
${it.obs ? `<div class="gx-b gx-of gx-w gx-an"><h4>📜 OBSERVAÇÃO OFICIAL</h4>${esc(it.obs)}</div>` : ''}
<div class="gx-b gx-of gx-w gx-an"><h4>📚 REGRA DE ORIGEM</h4>${it.regras.map((r) => `<div>Regra <b>${esc(r[0])}</b> · ${esc(r[1])}</div>`).join('')}</div></div></article>`;
  }

  function textoLei(it) {
    if (it.rev) return '<div class="rv">(Revogado)</div>';
    const cls = { par: 'par', inc: 'inc', ali: 'ali', ite: 'ite' };
    const rot = (t, r) => (t === 'par' ? (r === 'Parágrafo único' ? r + '.' : r) : t === 'inc' ? `${r} -` : t === 'ali' ? `${r})` : `${r}.`);
    return `<div class="gx-lei"><div class="cap"><b class="r">${esc(it.nome)}${/^Art\. \d+$/.test(it.nome) && it.n <= 9 ? 'º' : '.'}</b> ${ligaArt(it.caput)}</div>
${it.p.map(([t, r, x, up]) => `<div class="d ${cls[t] || ''}"><b class="r">${esc(rot(t, r))}</b> ${x === '(Revogado)' ? '<span class="rv">(Revogado)</span>' : ligaArt(x)}${up ? '<span class="gx-up">LC 227/2026</span>' : ''}</div>`).join('')}</div>`;
  }

  function fichaLc(it) {
    const x = it.x;
    const veja = [...new Set([...it.refs, ...it.citadoPor])].filter((n) => n !== it.n).slice(0, 14);
    return `<article class="gx-f" id="art-${it.nome.replace(/[^\w]/g, '')}"><div class="gx-hd lc"><div class="bg">${it.n}</div><div class="c">${esc(it.nome)}</div>
<div class="t">${esc(x && x.tit ? x.tit : (it.ctx[it.ctx.length - 1] || '').replace(/^.*?—\s*/, ''))}</div>
<div class="gx-tg"><span>LC 214/2025</span>${it.lc227 ? '<span>Atualizado pela LC 227/2026</span>' : ''}${it.vet ? '<span>Vetado</span>' : ''}${it.rev ? '<span>Revogado</span>' : ''}${it.anexos.map((a) => `<span>Anexo ${a}</span>`).join('')}</div></div>
<div class="gx-bd"><div class="gx-ctx gx-w">${it.ctx.map(esc).join(' › ')}</div>
${x && x.s ? `<div class="gx-b gx-sp gx-w gx-an"><h4>💬 EM PALAVRAS SIMPLES</h4>${ligaArt(x.s)}</div>` : ''}
${x && x.r ? `<div class="gx-b gx-ok gx-an"><h4>📌 REGRA PRINCIPAL</h4>${ligaArt(x.r)}</div>` : ''}
${x && x.q && x.q.length ? `<div class="gx-b gx-ex gx-an" style="background:#eef2ff"><h4 style="color:#3730a3">👥 QUEM A REGRA ENVOLVE</h4><ul>${x.q.map((q) => `<li>${esc(q)}</li>`).join('')}</ul></div>` : ''}
${x && x.pp && x.pp.length ? `<div class="gx-b gx-w gx-an"><h4 style="color:#1f2a5a">🧩 PARÁGRAFO POR PARÁGRAFO</h4><ul>${x.pp.map(([r, t]) => `<li><b>${esc(r)}</b> — ${ligaArt(t)}</li>`).join('')}</ul></div>` : ''}
${x && x.e ? `<div class="gx-b gx-ex gx-w gx-an"><h4>📦 EXEMPLO</h4>${ligaArt(x.e)}</div>` : ''}
<div class="gx-b gx-of gx-w gx-an"><h4>📜 TEXTO DA LEI (vigente)</h4>${textoLei(it)}</div>
${veja.length ? `<div class="gx-b gx-rl gx-w gx-an"><h4>⇄ VEJA TAMBÉM</h4><div class="gx-rel">${veja.map((n) => go('art', 'Art. ' + n, 'Art. ' + n)).join('')}</div></div>` : ''}</div></article>`;
  }

  const ficha = (it, aba = S.aba) => (aba === 'lc' ? fichaLc(it) : aba === 'cfop' ? fichaCfop(it) : fichaRej(it));
  const cmpHtml = (c) => `<article class="gx-cmp"><h3>${esc(c.t)}</h3><div class="s">${esc(c.s)}</div><div class="gx-cols" style="grid-template-columns:repeat(${c.c.length},1fr)">${c.c.map(([k, t]) => `<div class="gx-an"><b>${go('cfop', k)}</b>${t}</div>`).join('')}</div><div class="gx-k">${c.k}</div></article>`;

  // ------------------------------------------------------------------ tela
  function desenha() {
    const raiz = document.getElementById('gxRaiz');
    if (!raiz) return;
    css();
    const d = S.dados[S.aba];
    const L = d ? filtra() : [];
    const sel = lista().find((it) => String(chave(it)) === String(S.sel[S.aba]));
    const chip = (f, t) => `<button class="gx-chip ${S.filtro === f ? 'on' : ''}" data-f="${f}">${t}</button>`;
    let chips = '';
    if (S.aba === 'cfop') chips = chip('todos', 'Todos') + chip('ent', 'Entradas') + chip('sai', 'Saídas') + chip('int', 'Internas') + chip('ies', 'Interestaduais') + chip('ext', 'Exterior') + chip('dev', 'Devoluções') + chip('conf', 'Mais confundidos');
    if (S.aba === 'rej') chips = chip('todos', 'Todas') + chip('comp', 'Com explicação completa');
    if (S.aba === 'lc') chips = chip('todos', 'Todos os artigos') + chip('lc227', 'Alterados pela LC 227/2026');
    const cats = S.aba === 'rej' && d ? [...new Set(d.rej.map((r) => r.cat))].sort() : [];
    let lis = '', grupo = '';
    if (S.aba === 'cfop' && S.filtro === 'conf') lis = '<div class="gx-vz">As comparações aparecem ao lado.</div>';
    else for (const it of L.slice(0, 1200)) {
      const g = S.aba === 'lc' ? (it.ctx[1] || it.ctx[0] || '') : S.aba === 'cfop' ? `${it.grupo} · ${it.grupoNome}` : it.cat;
      if (g !== grupo) { grupo = g; lis += `<div class="gx-gt">${esc(g.replace(/\s+—\s+/, ' · '))}</div>`; }
      const k = chave(it);
      const t = S.aba === 'lc' ? (it.rev ? '(Revogado)' : it.vet ? '(Vetado)' : it.caput) : S.aba === 'cfop' ? it.tit : it.msg.replace(/^(Rejeição|Uso Denegado|Alerta):\s*/i, '');
      lis += `<div class="gx-li ${String(k) === String(S.sel[S.aba]) ? 'on' : ''}" data-k="${esc(k)}"><b>${esc(S.aba === 'lc' ? k.replace('Art. ', 'Art. ') : k)}</b><span>${esc(t)}</span></div>`;
    }
    const corpo = !d ? '<div class="gx-vz">Carregando…</div>'
      : (S.aba === 'cfop' && S.filtro === 'conf') ? d.confundem.map(cmpHtml).join('')
        : sel ? ficha(sel) : '<div class="gx-vz">Escolha um item na lista.</div>';
    const escopo = S.aba === 'lc' ? ['este artigo', 'este capítulo', 'a lei inteira'] : S.aba === 'cfop' ? ['este CFOP', 'este grupo', 'os 619 CFOPs'] : ['esta rejeição', 'esta categoria', 'todas as rejeições'];
    raiz.innerHTML = `<div class="gx">
      <div class="gx-top"><div class="ic">📚</div><div><h2>Guias de Consulta</h2><div class="sub">${d ? esc(d.versao) : ''}</div></div></div>
      <div class="gx-abas"><button class="gx-aba ${S.aba === 'lc' ? 'on' : ''}" data-aba="lc">Reforma Tributária · LC 214/2025<small>544 artigos</small></button>
        <button class="gx-aba ${S.aba === 'cfop' ? 'on' : ''}" data-aba="cfop">CFOP<small>619 códigos</small></button>
        <button class="gx-aba ${S.aba === 'rej' ? 'on' : ''}" data-aba="rej">Rejeições NF-e e NFC-e<small>877 códigos</small></button></div>
      <div class="gx-lay"><aside class="gx-side"><input id="gxQ" value="${esc(S.q)}" placeholder="${S.aba === 'lc' ? 'Buscar artigo ou palavra (ex.: 127, split payment, Simples)' : S.aba === 'cfop' ? 'Buscar código ou palavra (ex.: 5405, conserto, ST)' : 'Buscar código ou palavra (ex.: 518, CFOP, duplicidade)'}">
        ${cats.length ? `<select id="gxCat"><option value="">Todas as categorias</option>${cats.map((c) => `<option ${S.cat === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>` : ''}
        <div class="gx-chips">${chips}</div><div class="gx-cnt">${d ? `${L.length} ${S.aba === 'lc' ? 'artigos' : S.aba === 'cfop' ? 'códigos' : 'rejeições'}` : ''}</div>
        <div class="gx-list">${lis || '<div class="gx-vz">Nada encontrado.</div>'}</div></aside>
      <main><div class="gx-acts"><select id="gxEsc">${escopo.map((e, i) => `<option value="${i}">${e}</option>`).join('')}</select>
        <button class="gx-bt" id="gxPdf">⬇ Gerar PDF</button><button class="gx-bt s" id="gxHtml">✨ Gerar HTML animado</button><span class="gx-msg">${esc(S.msg)}</span></div>
        <div id="gxCorpo">${corpo}</div></main></div></div>`;
    const $ = (s) => raiz.querySelector(s);
    raiz.querySelectorAll('[data-aba]').forEach((b) => { b.onclick = () => trocaAba(b.dataset.aba); });
    raiz.querySelectorAll('[data-f]').forEach((b) => { b.onclick = () => { S.filtro = b.dataset.f; desenha(); }; });
    raiz.querySelectorAll('.gx-li').forEach((b) => { b.onclick = () => { S.sel[S.aba] = S.aba === 'rej' ? +b.dataset.k : b.dataset.k; S.msg = ''; desenha(); }; });
    const q = $('#gxQ');
    q.oninput = () => { S.q = q.value; const pos = q.selectionStart; desenha(); const q2 = document.getElementById('gxQ'); q2.focus(); q2.setSelectionRange(pos, pos); };
    if ($('#gxCat')) $('#gxCat').onchange = (e) => { S.cat = e.target.value; desenha(); };
    $('#gxPdf').onclick = () => exporta('pdf', +$('#gxEsc').value);
    $('#gxHtml').onclick = () => exporta('html', +$('#gxEsc').value);
    $('#gxCorpo').onclick = (ev) => {
      const a = ev.target.closest('[data-go]');
      if (!a) return;
      ev.preventDefault();
      const [tipo, v] = a.dataset.go.split(/:(.+)/);
      const aba = tipo === 'art' ? 'lc' : tipo;
      S.sel[aba] = aba === 'rej' ? +v : v;
      if (aba !== S.aba) trocaAba(aba); else { S.filtro = 'todos'; desenha(); }
      const m = document.querySelector('#gxCorpo'); if (m) m.scrollIntoView({ block: 'start' });
    };
  }

  async function trocaAba(aba) {
    S.aba = aba; S.q = ''; S.filtro = 'todos'; S.cat = ''; S.msg = '';
    desenha();
    await carrega(aba);
    desenha();
  }

  // ------------------------------------------------------------------ exportar
  function itensEscopo(escopo) {
    const all = lista();
    const sel = all.find((it) => String(chave(it)) === String(S.sel[S.aba]));
    if (escopo === 0) return sel ? [sel] : [];
    if (escopo === 2) return all;
    if (!sel) return [];
    if (S.aba === 'lc') { const g = sel.ctx.slice(0, 3).join('|'); return all.filter((it) => it.ctx.slice(0, 3).join('|') === g); }
    if (S.aba === 'cfop') return all.filter((it) => it.grupo === sel.grupo);
    return all.filter((it) => it.cat === sel.cat);
  }
  const TITULO = { lc: 'Reforma Tributária — LC 214/2025 artigo por artigo', cfop: 'Guia de CFOP', rej: 'Rejeições da NF-e e da NFC-e' };

  function docHtml(itens, animado) {
    const d = S.dados[S.aba];
    const capa = `<header class="capa"><div class="k">LIDDERA · FISCOCONT+</div><h1>${TITULO[S.aba]}</h1><p>${esc(d.versao)}</p><p>${itens.length} ${S.aba === 'lc' ? 'artigos' : S.aba === 'cfop' ? 'códigos' : 'rejeições'} · gerado em ${new Date().toLocaleDateString('pt-BR')}</p></header>`;
    const extra = S.aba === 'cfop' && itens.length > 50 ? `<h2 class="sec">CFOPs que mais se confundem</h2>${d.confundem.map(cmpHtml).join('')}` : '';
    const corpo = itens.map((it) => (animado ? ficha(it) : `<section class="pg">${ficha(it)}</section>`)).join('') + extra;
    const base = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${TITULO[S.aba]} · FiscoCont+</title><style>${CSS_FICHA}
body{margin:0;background:#eef1f7;font-family:'Segoe UI',Inter,Arial,sans-serif}.capa{background:linear-gradient(150deg,#1f2a5a,#2f4fd6 70%,#0f766e);color:#fff;padding:48px 6vw 40px}
.capa .k{font-size:12px;letter-spacing:.24em;opacity:.8}.capa h1{font-size:44px;margin:12px 0 8px;line-height:1.05}.capa p{opacity:.9;margin:4px 0}.sec{font-size:13px;letter-spacing:.12em;color:#64748b;margin:22px 0 10px}
.gx-go{color:#1f2a5a}`;
    if (!animado) {
      return `${base}
@page{size:A4;margin:12mm}body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact}.capa{page-break-after:always;min-height:240mm;box-sizing:border-box;padding:70mm 18mm}
.pg{page-break-inside:avoid;break-inside:avoid;margin-bottom:8mm}.gx-f{box-shadow:none;border:1px solid #e2e8f0}.gx-cmp{box-shadow:none;border:1px solid #e2e8f0;break-inside:avoid}</style></head><body>${capa}<main style="padding:0">${corpo}</main></body></html>`;
    }
    return `${base}
.wrap{max-width:1100px;margin:0 auto;padding:22px 4vw 60px}.busca{position:sticky;top:0;z-index:5;background:#eef1f7;padding:10px 0}.busca input{width:100%;border:1.5px solid #c7d2fe;border-radius:12px;padding:11px 14px;font-size:15px;outline:none}
.gx-an{opacity:0;transform:translateY(16px);transition:opacity .5s ease,transform .5s ease}.gx-an.vis{opacity:1;transform:none}
.gx-f.flash{box-shadow:0 0 0 4px #a5b4fc}.gx-f .gx-hd .c{transition:letter-spacing .6s}.gx-f:not(.vis) .gx-hd .c{letter-spacing:.2em;opacity:.3}.gx-f.vis .gx-hd .c{letter-spacing:0;opacity:1}
.gx-cols div.vis{animation:pulso 1.4s ease .3s both}@keyframes pulso{0%{border-color:transparent}40%{border-color:#a5b4fc;background:#eef2ff}100%{border-color:transparent}}
@media(max-width:800px){.gx-bd,.gx-cols{grid-template-columns:1fr!important}.gx-w{grid-column:auto}}</style></head><body>${capa}<div class="wrap"><div class="busca"><input id="q" placeholder="Buscar nesta página"></div>${corpo}</div>
<script>
const io=new IntersectionObserver((es)=>es.forEach((e)=>{if(e.isIntersecting){const k=[...e.target.parentElement.children].indexOf(e.target);e.target.style.transitionDelay=(k*70)+'ms';e.target.classList.add('vis');io.unobserve(e.target);}}),{threshold:.12});
document.querySelectorAll('.gx-an,.gx-f').forEach((e)=>io.observe(e));
document.addEventListener('click',(ev)=>{const a=ev.target.closest('[data-go]');if(!a)return;const id=a.getAttribute('href').slice(1);const el=document.getElementById(id);if(!el)return;ev.preventDefault();el.scrollIntoView({behavior:'smooth',block:'start'});el.classList.add('flash');setTimeout(()=>el.classList.remove('flash'),1400);});
const N=(s)=>s.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();
document.getElementById('q').addEventListener('input',(e)=>{const q=N(e.target.value.trim());document.querySelectorAll('.gx-f,.gx-cmp').forEach((f)=>{const ok=!q||N(f.innerText).includes(q);f.style.display=ok?'':'none';if(ok)f.querySelectorAll('.gx-an').forEach((x)=>x.classList.add('vis'));});});
<\/script></body></html>`;
  }

  async function exporta(tipo, escopo) {
    if (!S.dados[S.aba]) return;
    const itens = itensEscopo(escopo);
    if (!itens.length) { S.msg = 'Escolha um item na lista.'; desenha(); return; }
    const sel = lista().find((it) => String(chave(it)) === String(S.sel[S.aba]));
    const nomeBase = { lc: 'LC214', cfop: 'Guia_CFOP', rej: 'Rejeicoes_NFe' }[S.aba] + (escopo === 0 && sel ? `_${String(chave(sel)).replace(/[^\w]/g, '')}` : escopo === 1 ? '_parte' : '_completo');
    S.msg = tipo === 'pdf' ? 'Gerando o PDF…' : 'Gerando o HTML…'; desenha();
    const html = docHtml(itens, tipo === 'html');
    const r = tipo === 'pdf' ? await window.fiscocont.guias.pdf({ html, nome: `${nomeBase}.pdf` }) : await window.fiscocont.guias.html({ html, nome: `${nomeBase}.html` });
    S.msg = r && r.error ? r.error : r && r.cancelado ? '' : r && r.caminho ? `Salvo: ${r.caminho}` : '';
    desenha();
  }

  window._guiasEntrar = async () => {
    desenha();
    await carrega(S.aba);
    desenha();
  };
})();
