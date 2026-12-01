'use strict';
// Levantamento Contador EMPRESAS-SEFIN (só o Admin) — pedido do Rafael, 01/12/2026.
//
// Portal do Contribuinte da SEFIN-RO → "Alteração de contador" (https://portalcontribuinte.sefin.ro.gov.br/app/alteracaocontador/),
// com o e-CPF do contador (a mesma entrada do Fisconforme e dos DAREs):
//   • LEVANTAMENTO: para cada Inscrição Estadual da lista, clica em "Alterar Dados" e lê as INFORMAÇÕES FISCAIS
//     (Data Início da Escrituração e CNPJ/CPF do Contador). Situação: sem contador (vazio) · nosso (o CPF do e-CPF em uso)
//     · outro contador. Só lê.
//   • CADASTRAR: só quando o Admin clica, só nas empresas escolhidas e só onde o CNPJ/CPF do Contador está VAZIO.
//     Preenche a Data Início da Escrituração (padrão 01/01/2026; se já houver uma data, ela fica) e o CPF do contador,
//     clica em "Salvar Alterações" e confere abrindo a empresa de novo. Empresa com outro contador nunca é alterada.
//   • O CPF do contador NÃO fica no código: vem do e-CPF escolhido no Fisconforme (configuração deste computador).
// Guarda o resultado na nuvem (coleção contador_sefin: um documento por IE + _meta).

const fs = require('fs');
const path = require('path');
const auth = require('./auth');
const fisc = require('./fisconforme');

const P = fisc.portal;
const URL_ALT = 'https://portalcontribuinte.sefin.ro.gov.br/app/alteracaocontador/';
const HOST_PORTAL = /(^|\.)portalcontribuinte\.sefin\.ro\.gov\.br$/i;
const SSO_PORTAL = [
  'https://sitafesec-sso-int.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url='
    + encodeURIComponent('http://portalcontribuinte.sefin.ro.gov.br/SsoLogin') + '&login_template=default',
  'https://sitafesec-sso-int.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url='
    + encodeURIComponent(URL_ALT) + '&login_template=default',
];
const COL = 'contador_sefin';
const CANAL = 'contador:progresso';

let D = null;                 // { userData, notificar(canal, dados) }
function init(deps) { D = deps; }

function _ehAdmin() { const s = auth.sessao(); return !!(s && s.perfil === 'admin'); }
function _exige() { if (!_ehAdmin()) throw new Error('Acesso restrito ao Admin.'); }
function _fs() { const db = auth.db(); if (!db) throw new Error('Entre com o seu usuário.'); return { db, f: auth.fsMod() }; }
const _sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const _so = (s) => String(s || '').replace(/\D/g, '');
const _mesmaIE = (a, b) => _so(a).replace(/^0+/, '') === _so(b).replace(/^0+/, '');
function _prog(txt, extra) { try { D.notificar(CANAL, { txt, ...(extra || {}) }); } catch (_) {} }

// contador em uso = o e-CPF escolhido no Fisconforme (nunca gravado no código)
function contador() {
  const c = P.cfg() || {};
  const cpf = _so(c.cpf);
  return { cpf, nome: c.nome || '', mascara: cpf.length === 11 ? `${cpf.slice(0, 3)}.***.***-${cpf.slice(9)}` : '' };
}

// ------------------------------------------------------------------ ajudantes da janela (a mesma do Fisconforme)
async function _jsF(code, limite = 15000) {
  const w = P.win(); if (!w || w.isDestroyed()) return null;
  let frames = [];
  try { frames = w.webContents.mainFrame.framesInSubtree; } catch (_) { frames = [w.webContents.mainFrame]; }
  for (const fr of frames) {
    try {
      const r = await Promise.race([fr.executeJavaScript(code, true), new Promise((_r, rej) => setTimeout(() => rej(new Error('tempo')), limite))]);
      if (r) return { r, fr };
    } catch (_) {}
  }
  return null;
}
const _noFrame = (fr, code) => Promise.race([fr.executeJavaScript(code, true), new Promise((_r, rej) => setTimeout(() => rej(new Error('a página não respondeu')), 20000))]);
async function _espera(code, ms, passo = 700) {
  const ate = Date.now() + ms;
  while (Date.now() < ate) { const x = await _jsF(code); if (x) return x; await _sleep(passo); }
  return null;
}
async function _print(nome) {
  try { const img = await P.win().webContents.capturePage(); fs.writeFileSync(path.join(D.userData(), nome), img.toPNG()); } catch (_) {}
}

// ------------------------------------------------------------------ scripts das páginas
const JS_BASE = `const limpa = (s) => String(s == null ? "" : s).replace(/\\s+/g, " ").trim();
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const selIE = () => [...document.querySelectorAll('select')].find((s) => [...s.options].some((o) => /^\\s*\\d{8,14}\\s*-\\s*\\S/.test(o.textContent)));
  const botao = (re) => [...document.querySelectorAll('input[type=submit], input[type=button], button, a')].filter(vis).find((x) => re.test(limpa(x.value || x.innerText || '')));
  // campo que vem logo depois do rótulo, na ordem da página (o portal usa rótulo em cima e campo embaixo)
  const campo = (re) => {
    const rots = [...document.querySelectorAll('label, td, th, span, div, p, b, strong, dt, h5, h6')]
      .filter((e) => re.test(limpa(e.innerText)) && limpa(e.innerText).length < 80 && !e.querySelector('input, select, textarea'));
    for (const r of rots) {
      const f = [...document.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]), select, textarea')]
        .find((i) => r.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (f) return f;
    }
    return null;
  };
  const setv = (el, v) => { const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value'); if (d && d.set) d.set.call(el, v); else el.value = v;
    ['input', 'keyup', 'change', 'blur'].forEach((t) => el.dispatchEvent(new Event(t, { bubbles: true }))); };`;

const JS_LISTA = `(() => { ${JS_BASE}
  const s = selIE(); if (!s) return null;
  if (!botao(/^alterar\\s+dados$/i)) return null;
  const ies = [...s.options].map((o) => ({ v: o.value, t: limpa(o.textContent) })).filter((o) => /^\\d{8,14}\\s*-/.test(o.t));
  return ies.length ? { ies } : null; })()`;

const jsAbrir = (v) => `(() => { ${JS_BASE}
  const s = selIE(); if (!s) return { erro: 'a lista de inscrições não apareceu' };
  if (s.value !== ${JSON.stringify(v)}) setv(s, ${JSON.stringify(v)});
  const b = botao(/^alterar\\s+dados$/i); if (!b) return { erro: 'o botão Alterar Dados não apareceu' };
  b.click(); return { ok: true }; })()`;

const RE_DATA = '/^data\\s+in[ií]cio\\s+da\\s+escritura[cç][aã]o\\s*:?$/i';
const RE_CONT = '/^cnpj\\s*\\/\\s*cpf\\s+do\\s+contador\\s*:?$/i';

const JS_FORM = `(() => { ${JS_BASE}
  const t = document.body ? document.body.innerText : '';
  if (!/ALTERA[CÇ][AÃ]O\\s+DE\\s+CONTADOR/i.test(t) || !/CPF\\s+do\\s+Contador/i.test(t)) return null;
  const fd = campo(${RE_DATA}), fc = campo(${RE_CONT});
  const v = (re) => limpa((t.match(re) || [])[1] || '');
  return { form: true,
    ie: v(/Inscri[cç][aã]o Estadual\\s*:?\\s*(\\d{8,14})/i), cnpj: v(/(?:^|\\n)\\s*CNPJ\\s*:?\\s*\\n?\\s*([\\d./-]{14,18})/), razao: v(/Raz[aã]o Social\\s*:?\\s*\\n?\\s*([^\\n]+)/i),
    data: fd ? limpa(fd.value) : '', contador: fc ? limpa(fc.value) : '', achouData: !!fd, achouCont: !!fc,
    bloqueado: !!(fc && (fc.readOnly || fc.disabled)), temSalvar: !!botao(/^salvar\\s+altera[cç](ões|oes)$/i) }; })()`;

const jsSalvar = (data, cpf) => `(() => { ${JS_BASE}
  window.__fcMsgs = [];
  window.alert = (m) => { window.__fcMsgs.push(String(m)); };
  window.confirm = (m) => { window.__fcMsgs.push(String(m)); return true; };
  const fd = campo(${RE_DATA}), fc = campo(${RE_CONT});
  if (!fc) return { erro: 'o campo CNPJ/CPF do Contador não apareceu' };
  if (limpa(fc.value).replace(/\\D/g, '')) return { erro: 'a empresa já tem contador informado — nada foi alterado' };
  if (fc.readOnly || fc.disabled) return { erro: 'o portal não deixa editar o CNPJ/CPF do Contador desta empresa' };
  if (fd && !limpa(fd.value) && ${JSON.stringify(data)}) setv(fd, ${JSON.stringify(data)});
  setv(fc, ${JSON.stringify(cpf)});
  const b = botao(/^salvar\\s+altera[cç](ões|oes)$/i); if (!b) return { erro: 'o botão Salvar Alterações não apareceu' };
  b.click(); return { ok: true }; })()`;

const JS_POS = `(() => { ${JS_BASE}
  const msgs = (window.__fcMsgs || []).filter(Boolean);
  const avisos = [...document.querySelectorAll('.alert, .error, .erro, .sucesso, .success, .msg, .mensagem, .toast, .swal2-html-container, [role=alert], font[color]')]
    .filter(vis).map((e) => limpa(e.innerText)).filter((x) => x && x.length < 300);
  return { msgs: msgs.concat(avisos).slice(0, 5) }; })()`;

// ------------------------------------------------------------------ entrada no portal
async function _entrar() {
  P.canal(CANAL);
  _prog('Entrando no portal da SEFIN com o certificado do contador…');
  await P.loginSso();
  await P.janela();
  _prog('Abrindo a Alteração de contador…');
  await P.vai(URL_ALT, 45000);
  const ate = Date.now() + 100000;
  let ssoTent = 0, cliques = 0, voltas = 0, ult = '';
  while (Date.now() < ate) {
    const f = await _jsF(JS_LISTA);
    if (f) { P.log(`alteração de contador aberta: ${f.r.ies.length} inscrição(ões) na lista`); return f.r.ies; }
    const u = new URL(P.win().webContents.getURL() || 'about:blank');
    if (P.ehSso(u.host)) {
      const st = await P.js(P.JS_ESTADO_LOGIN).catch(() => null);
      if (st && st.texto !== ult) { P.log(`SSO (portal): ${st.texto}`); ult = st.texto; }
      if (st && st.captcha) throw new Error('O portal pediu captcha na entrada e o levantamento parou. Entre uma vez pelo navegador e tente de novo depois.');
      if (st && st.temEntrar && cliques < 3) { await P.js(P.JS_CLICA_ENTRAR); cliques++; P.log('clicou em Entrar'); await _sleep(3000); continue; }
      if (ssoTent < SSO_PORTAL.length && !(st && st.mostraCpf)) { P.log(`tentando a entrada por certificado (${ssoTent + 1})`); await P.vai(SSO_PORTAL[ssoTent++], 60000); continue; }
    } else if (HOST_PORTAL.test(u.host) && !/alteracaocontador/i.test(u.pathname) && voltas < 4) {
      voltas++; await _sleep(1500); await P.vai(URL_ALT, 45000); continue;
    }
    await _sleep(1500);
  }
  await _print('contador_login.png');
  throw new Error('Não consegui abrir a Alteração de contador no Portal do Contribuinte. Ligue "Mostrar a janela da consulta" no Fisconforme e tente de novo para ver onde parou. '
    + 'O print da última tela e o passo a passo ficaram em "contador_login.png" e "fisconforme_log.txt", na pasta de dados do FiscoCont+.');
}

// abre o formulário de uma inscrição e devolve o que está nas Informações Fiscais
async function _abrirForm(ie) {
  let f = await _jsF(JS_LISTA);
  if (!f) { await P.vai(URL_ALT, 45000); f = await _espera(JS_LISTA, 30000); }
  if (!f) throw new Error('a lista de inscrições não abriu');
  const op = f.r.ies.find((x) => x.t.startsWith(ie)) || f.r.ies.find((x) => _mesmaIE(x.t.split('-')[0], ie));
  if (!op) throw new Error('a inscrição não está na lista do contador');
  const r = await _noFrame(f.fr, jsAbrir(op.v));
  if (r && r.erro) throw new Error(r.erro);
  await _sleep(1200);
  const res = await _espera(JS_FORM, 30000, 800);
  if (!res) { await _print('contador_form.png'); throw new Error('o formulário de alteração de contador não abriu'); }
  if (res.r.ie && !_mesmaIE(res.r.ie, ie)) throw new Error(`o portal abriu outra inscrição (${res.r.ie})`);
  if (!res.r.achouCont) { await _print('contador_form.png'); throw new Error('não achei o campo CNPJ/CPF do Contador no formulário'); }
  return res;
}

function _situacao(form, cpf) {
  const c = _so(form.contador);
  if (!c) return 'sem';
  return cpf && c === cpf ? 'nosso' : 'outro';
}

// ------------------------------------------------------------------ levantamento (só leitura)
async function ler() {
  _exige();
  const ct = contador();
  if (!ct.cpf) throw new Error('Escolha o certificado (e-CPF) do contador no módulo Fisconforme antes do levantamento.');
  P.ocupar(); P.limpaLog();
  const inicio = Date.now(), lid = new Date().toISOString();
  try {
    const ies = await _entrar();
    if (!ies.length) throw new Error('A lista de inscrições do contador veio vazia no portal.');
    const { db, f } = _fs();
    const cont = { sem: 0, nosso: 0, outro: 0, erro: 0 };
    for (let i = 0; i < ies.length; i++) {
      const m = ies[i].t.match(/^(\d{8,14})\s*-\s*(.+)$/);
      const ie = m ? m[1] : _so(ies[i].t), nome = m ? m[2].trim() : ies[i].t;
      _prog(`Lendo ${i + 1} de ${ies.length} · ${nome}`, { i: i + 1, n: ies.length });
      let doc;
      try {
        let res;
        try { res = await _abrirForm(ie); } catch (e1) { P.log(`${ie}: ${e1.message} · tentando de novo`); await P.vai(URL_ALT, 45000); res = await _abrirForm(ie); }
        const sit = _situacao(res.r, ct.cpf);
        cont[sit]++;
        doc = { ie, nome, razao: res.r.razao || nome, cnpj: _so(res.r.cnpj), data: res.r.data, contador: _so(res.r.contador), situacao: sit,
          bloqueado: !!res.r.bloqueado, lidoEm: lid, erro: '' };
        P.log(`${ie} ${nome}: ${sit} (${res.r.data || 'sem data'} · ${res.r.contador ? 'contador informado' : 'sem contador'})`);
      } catch (e) {
        cont.erro++; P.log(`${ie} ${nome}: ${e.message || e}`);
        doc = { ie, nome, situacao: 'erro', lidoEm: lid, erro: String(e.message || e).slice(0, 200) };
      }
      await f.setDoc(f.doc(db, COL, ie), doc, { merge: true });
      try { D.notificar('contador:empresa', { i: i + 1, n: ies.length }); } catch (_) {}
      await P.vai(URL_ALT, 45000);
    }
    const ses = auth.sessao() || {};
    const meta = { ultimaLeitura: lid, por: ses.nome || ses.email || '', empresas: ies.length, ...cont, duracaoSeg: Math.round((Date.now() - inicio) / 1000),
      ies: ies.map((x) => (x.t.match(/^(\d{8,14})/) || [])[1]).filter(Boolean) };
    await f.setDoc(f.doc(db, COL, '_meta'), meta, { merge: false });
    _prog('', { fim: true });
    return { ok: true, ...meta };
  } catch (e) {
    P.log(`contador: parou · ${e.message || e}`); _prog('', { fim: true });
    throw e;
  } finally { P.liberar(true); }
}

async function dados() {
  _exige();
  const { db, f } = _fs();
  const snap = await f.getDocs(f.collection(db, COL));
  let meta = null; const lista = [];
  snap.forEach((d) => { if (d.id === '_meta') meta = d.data(); else lista.push(d.data()); });
  const atuais = meta && Array.isArray(meta.ies) ? new Set(meta.ies) : null;
  const ct = contador();
  return { meta, lista: lista.filter((x) => !atuais || atuais.has(x.ie)), contador: { nome: ct.nome, mascara: ct.mascara, ok: !!ct.cpf } };
}

// ------------------------------------------------------------------ cadastrar o contador (só onde está vazio)
async function cadastrar({ ies, dataInicio }) {
  _exige();
  const ct = contador();
  if (!ct.cpf) throw new Error('Escolha o certificado (e-CPF) do contador no módulo Fisconforme.');
  const data = String(dataInicio || '01/01/2026').trim();
  if (!/^\d{2}\/\d{2}\/\d{4}$/.test(data)) throw new Error('Data de início inválida (use DD/MM/AAAA).');
  const lista = [...new Set((ies || []).map(_so).filter(Boolean))];
  if (!lista.length) throw new Error('Nenhuma empresa escolhida.');
  P.ocupar(); P.limpaLog();
  const { db, f } = _fs();
  const ses = auth.sessao() || {};
  const out = [];
  try {
    await _entrar();
    for (let i = 0; i < lista.length; i++) {
      const ie = lista[i];
      _prog(`Cadastrando ${i + 1} de ${lista.length} · IE ${ie}`, { i: i + 1, n: lista.length });
      const reg = { ie, ok: false, msg: '' };
      try {
        const res = await _abrirForm(ie);
        if (_so(res.r.contador)) {
          reg.msg = 'a empresa já tem contador informado — nada foi alterado';
        } else {
          const s = await _noFrame(res.fr, jsSalvar(data, ct.cpf));
          if (s && s.erro) throw new Error(s.erro);
          await _sleep(3000);
          const pos = await _jsF(JS_POS);
          const msgs = (pos && pos.r.msgs) || [];
          P.log(`${ie}: salvar → ${msgs.join(' | ') || 'sem mensagem'}`);
          // confere: abre a empresa de novo e lê o que ficou gravado
          await P.vai(URL_ALT, 45000);
          const ver = await _abrirForm(ie);
          const gravou = _so(ver.r.contador) === ct.cpf;
          reg.ok = gravou;
          reg.data = ver.r.data;
          reg.msg = gravou ? `cadastrado · data de início ${ver.r.data || data}` : `o portal não gravou${msgs.length ? `: ${msgs.join(' · ')}` : ''}`;
          if (!gravou) await _print(`contador_${ie}.png`);
          await f.setDoc(f.doc(db, COL, ie), {
            ie, data: ver.r.data, contador: _so(ver.r.contador), situacao: _situacao(ver.r, ct.cpf), lidoEm: new Date().toISOString(), erro: '',
            cadastro: { em: new Date().toISOString(), por: ses.nome || ses.email || '', ok: gravou, msg: reg.msg },
          }, { merge: true });
        }
      } catch (e) {
        reg.msg = String(e.message || e).slice(0, 200);
        P.log(`${ie}: cadastro parou · ${reg.msg}`);
        await f.setDoc(f.doc(db, COL, ie), { cadastro: { em: new Date().toISOString(), por: ses.nome || ses.email || '', ok: false, msg: reg.msg } }, { merge: true });
      }
      out.push(reg);
      try { D.notificar('contador:empresa', { i: i + 1, n: lista.length }); } catch (_) {}
      await P.vai(URL_ALT, 45000);
    }
    _prog('', { fim: true });
    return { ok: true, resultado: out, cadastrados: out.filter((x) => x.ok).length };
  } catch (e) {
    P.log(`contador: cadastro parou · ${e.message || e}`); _prog('', { fim: true });
    throw e;
  } finally { P.liberar(true); }
}

module.exports = { init, ler, dados, cadastrar, contador: () => { _exige(); const c = contador(); return { nome: c.nome, mascara: c.mascara, ok: !!c.cpf }; } };
