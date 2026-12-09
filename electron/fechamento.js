'use strict';
// Fechamento do Simples Nacional da equipe (Simples Nacional · aba "Fechamento da equipe").
//
// Firestore, coleção fechamento_sn:
//   • cadastro            → { empresas: { id: { nome, cnpj, analista, desde: 'AAAA-MM', ativa, saida, ordem } }, analistas: [nomes] }   (só o Admin grava)
//   • AAAA-MM (competência) → { empresas: { id: { nome, analista, esc, pgdas, das, fin, obs, alteradoPor, alteradoEm } } }
// Cada competência nasce do cadastro (mesmas empresas e analistas, etapas em branco). A data de finalização (fin)
// é automática: preenchida quando escrituração, PGDAS e DAS/DARE ficam Sim ou N/A; apagada se alguma etapa voltar.

const path = require('path');
const fs = require('fs');
const auth = require('./auth');

const COL = 'fechamento_sn';
const ETAPAS = ['esc', 'pgdas', 'das'];
const VALORES = ['Sim', 'Não', 'N/A', ''];
const RE_COMP = /^\d{4}-(0[1-9]|1[0-2])$/;

function _fs() {
  const db = auth.db();
  if (!db) throw new Error('Entre com o seu usuário para usar o fechamento.');
  return { db, f: auth.fsMod() };
}
function _ehAdmin() { const s = auth.sessao(); return !!(s && s.perfil === 'admin'); }
// vê o robô do Integra Contador e o botão "Iniciar robô": Admin ou quem o Admin liberar (Usuários › Módulos)
function _veRobo() { const s = auth.sessao(); return _ehAdmin() || !!(s && Array.isArray(s.modulos) && s.modulos.includes('fiscal-fech-robo')); }
function _quem() { const s = auth.sessao(); return s ? (s.nome || s.email) : ''; }
function _hojeBr() {
  const d = new Date();
  return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}`;
}
// Concluída = Escrituração e PGDAS (transmitido / confirmado na Receita). O "DAS enviado ao cliente" saiu do fechamento (Rafael, 17/11/2026).
const ETAPAS_FIM = ['esc', 'pgdas'];
function _concluida(r) { return ETAPAS_FIM.every((k) => r[k] === 'Sim' || r[k] === 'N/A'); }
function _dataBr(ts) {
  const d = ts && ts.toDate ? ts.toDate() : null;
  return d ? `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}` : _hojeBr();
}
function _novoId() { return 'e' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7); }
function _prox(c) { let [a, m] = c.split('-').map(Number); m++; if (m > 12) { m = 1; a++; } return `${a}-${String(m).padStart(2, '0')}`; }
// Filiais (Rafael, 19/11/2026): no Simples Nacional a apuração é única, feita pela matriz (LC 123/2006, art. 18;
// Resolução CGSN 140/2018, art. 38). A filial segue a PGDAS da matriz: não é consultada nem guarda documentos.
const _dig = (c) => String(c || '').replace(/\D/g, '');
function matrizDe(cad, mes, id) {
  const c = _dig((cad[id] || {}).cnpj);
  if (c.length !== 14 || c.slice(8, 12) === '0001') return '';
  return Object.keys(mes).find((k) => { const x = _dig((cad[k] || {}).cnpj); return k !== id && x.length === 14 && x.slice(0, 8) === c.slice(0, 8) && x.slice(8, 12) === '0001'; }) || '';
}
function filiaisDe(cad, mes, idMatriz) { return Object.keys(mes).filter((k) => matrizDe(cad, mes, k) === idMatriz); }
function _semMovimento(obs) { return /zerad|sem\s+movimento/i.test(String(obs || '')); }

// Analistas cadastradas sem empresa ainda (entram na lista na primeira abertura do Admin).
const ANALISTAS_NOVAS = ['Taynara'];
function _nomeAn(n) { return String(n || '').trim().replace(/\s+/g, ' ').replace(/(^|\s)(\S)/g, (m, s, l) => s + l.toUpperCase()); }
function _chaveAn(n) { return _nomeAn(n).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, ''); }
function _uneNomes(...listas) {
  const vistos = new Map();
  for (const l of listas) for (const n of l || []) { const k = _chaveAn(n); if (k && !vistos.has(k)) vistos.set(k, _nomeAn(n)); }
  return [...vistos.values()].sort((a, b) => a.localeCompare(b, 'pt-BR'));
}

function _seed() {
  try { return JSON.parse(fs.readFileSync(path.join(__dirname, 'fechamento-seed.json'), 'utf-8')); } catch (_) { return null; }
}

// Primeira vez (só o Admin): grava o cadastro com as empresas da planilha da equipe e a competência dela já preenchida.
async function _garanteCadastro() {
  const { db, f } = _fs();
  const ref = f.doc(db, COL, 'cadastro');
  const snap = await f.getDoc(ref);
  if (snap.exists()) {
    const d = snap.data();
    // Lista de analistas (versão 2.1.51): na primeira abertura do Admin nasce com as que já têm empresas + as novas da equipe.
    if (!Array.isArray(d.analistas) && _ehAdmin()) {
      const nomes = _uneNomes(Object.values(d.empresas || {}).map((c) => c.analista), ANALISTAS_NOVAS);
      try { await f.updateDoc(ref, { analistas: nomes }); } catch (_) {}
    }
    return d.empresas || {};
  }
  if (!_ehAdmin()) return {};
  const seed = _seed();
  if (!seed) return {};
  const cad = {}, mes = {};
  for (const e of seed.empresas) {
    cad[e.id] = { nome: e.nome, cnpj: '', analista: e.analista, desde: seed.competencia, ativa: true, ordem: e.ordem };
    const r = { nome: e.nome, analista: e.analista, esc: e.esc, pgdas: e.pgdas, das: e.das, obs: e.obs, fin: '' };
    if (_concluida(r)) r.fin = _hojeBr();
    mes[e.id] = r;
  }
  await f.runTransaction(db, async (tx) => {
    const s2 = await tx.get(ref);
    if (s2.exists()) return;
    tx.set(ref, { empresas: cad, analistas: _uneNomes(seed.empresas.map((x) => x.analista), ANALISTAS_NOVAS), criadoPor: _quem(), criadoEm: f.serverTimestamp() });
    tx.set(f.doc(db, COL, seed.competencia), { empresas: mes, criadoPor: _quem(), criadoEm: f.serverTimestamp() }, { merge: true });
  });
  return cad;
}

function _vale(c, comp) {
  return c && (c.desde || '0000-00') <= comp && (c.ativa !== false || (c.saida && comp < c.saida));
}

// Abre a competência: cria se não existir e inclui empresas do cadastro que ainda não estão nela.
async function abrir(comp) {
  if (!RE_COMP.test(comp || '')) throw new Error('Competência inválida.');
  const { db, f } = _fs();
  const cad = await _garanteCadastro();
  const ref = f.doc(db, COL, comp);
  await f.runTransaction(db, async (tx) => {
    const s = await tx.get(ref);
    const atual = s.exists() ? (s.data().empresas || {}) : {};
    const faltam = {}, sobram = [];
    for (const [id, c] of Object.entries(cad)) {
      if (!atual[id] && _vale(c, comp)) faltam[id] = { nome: c.nome, analista: c.analista || '', esc: '', pgdas: '', das: '', obs: '', fin: '' };
      if (atual[id] && c.ativa === false && c.saida && comp >= c.saida) sobram.push(id);     // inativada num mês anterior
    }
    // regra nova (só Escrituração + PGDAS): quem já cumpre e está sem data de finalização ganha a data da última marcação
    const semData = Object.entries(atual).filter(([id, r]) => !sobram.includes(id) && _concluida(r) && !r.fin);
    const segue = [];                                  // filial com a PGDAS diferente da matriz
    for (const id of Object.keys(atual)) {
      if (sobram.includes(id)) continue;
      const m = matrizDe(cad, atual, id);
      if (m && (atual[id].pgdas || '') !== (atual[m].pgdas || '')) segue.push([id, atual[m].pgdas || '']);
    }
    if (!s.exists()) tx.set(ref, { empresas: faltam, criadoPor: _quem(), criadoEm: f.serverTimestamp() });
    else if (Object.keys(faltam).length || sobram.length || semData.length || segue.length) {
      const upd = {};
      for (const [id, pg] of segue) {
        const nv = { ...atual[id], pgdas: pg };
        upd[`empresas.${id}.pgdas`] = pg;
        upd[`empresas.${id}.fin`] = _concluida(nv) ? (atual[id].fin || _hojeBr()) : '';
      }
      for (const [id, r] of Object.entries(faltam)) upd[`empresas.${id}`] = r;
      for (const id of sobram) upd[`empresas.${id}`] = f.deleteField();
      for (const [id, r] of semData) upd[`empresas.${id}.fin`] = _dataBr(r.alteradoEm);
      tx.update(ref, upd);
    }
  });
  return { ok: true };
}

let _unsubs = [];
function parar() { _unsubs.forEach((u) => { try { u(); } catch (_) {} }); _unsubs = []; }

// Escuta a competência e o cadastro em tempo real: qualquer marcação da equipe chega na hora.
function ouvir(comp, cb) {
  parar();
  const { db, f } = _fs();
  let mes = null, cad = null, lista = [], ig = {};
  const manda = () => {
    if (!mes || !cad) return;
    const analistas = _uneNomes(lista, Object.values(cad).filter((c) => c.ativa !== false).map((c) => c.analista), Object.values(mes).map((r) => r.analista));
    const linhas = Object.entries(mes).map(([id, r]) => {
      const c = cad[id] || {};
      const m = matrizDe(cad, mes, id);
      return {
        matriz: m ? ((cad[m] || {}).nome || mes[m].nome || 'matriz') : '', retifDe: _ehAdmin() ? (r.retifDe || '') : '',
        id, nome: c.nome || r.nome || '', cnpj: c.cnpj || '', analista: r.analista || c.analista || '', ordem: c.ordem ?? 9999,
        esc: r.esc || '', pgdas: r.pgdas || '', das: r.das || '', obs: r.obs || '', fin: r.fin || '',
        alteradoPor: r.alteradoPor || '', semMovimento: _semMovimento(r.obs), receita: _ehAdmin() ? (r.receita || null) : null, pgdasRobo: _ehAdmin() && !!r.pgdasRobo,
        inativa: c.ativa === false, saida: c.saida || '',
      };
    }).sort((a, b) => a.ordem - b.ordem || a.nome.localeCompare(b.nome));
    cb({ comp, linhas, analistas, admin: _ehAdmin(), integra: _veRobo() ? _integraPublico(ig) : { ativo: false } });   // Integra Contador: Admin ou quem ele liberar
  };
  _unsubs.push(f.onSnapshot(f.doc(db, COL, comp), (s) => { mes = s.exists() ? (s.data().empresas || {}) : {}; manda(); }, () => {}));
  if (_veRobo()) _unsubs.push(f.onSnapshot(f.doc(db, COL, 'integra'), (s) => { ig = s.exists() ? s.data() : {}; manda(); }, () => {}));
  _unsubs.push(f.onSnapshot(f.doc(db, COL, 'cadastro'), (s) => { const d = s.exists() ? s.data() : {}; cad = d.empresas || {}; lista = Array.isArray(d.analistas) ? d.analistas : []; manda(); }, () => {}));
}

// Situação do robô do Integra Contador para a tela (sem nada de chave: ela nunca vai para a nuvem).
function _integraPublico(d) {
  if (!d || !d.ativo) return { ativo: false };
  const hb = d.heartbeat && d.heartbeat.toMillis ? d.heartbeat.toMillis() : 0;
  const u = d.ultimo || null;
  return {
    ativo: true, online: !!hb && Date.now() - hb < 12 * 60 * 1000, roboNome: d.roboNome || '',
    rodando: d.rodando || null, pendente: !!(d.pedido && d.pedido.n > (d.atendido || 0)),
    ultimo: u ? { comp: u.comp, emBr: u.emBr || '', por: u.por || '', erro: u.erro || '', resumo: u.resumo || {}, total: u.total || 0 } : null,
  };
}

// Marca uma etapa ou a observação. A data de finalização é refeita na mesma gravação.
async function salvar(comp, id, campo, valor) {
  if (!RE_COMP.test(comp || '')) throw new Error('Competência inválida.');
  if (![...ETAPAS, 'obs'].includes(campo)) throw new Error('Campo inválido.');
  valor = String(valor ?? '');
  if (campo === 'obs') valor = valor.slice(0, 300);
  else if (!VALORES.includes(valor)) throw new Error('Valor inválido.');
  const { db, f } = _fs();
  const ref = f.doc(db, COL, comp);
  const refC = f.doc(db, COL, 'cadastro');
  await f.runTransaction(db, async (tx) => {
    const s = await tx.get(ref);
    const sc = await tx.get(refC);
    const mes = s.exists() ? (s.data().empresas || {}) : {};
    const cad = sc.exists() ? (sc.data().empresas || {}) : {};
    const r = mes[id] || null;
    if (!r) throw new Error('Empresa não está nessa competência.');
    if (campo === 'pgdas') {
      const m = matrizDe(cad, mes, id);
      if (m) throw new Error(`A PGDAS desta filial é a da matriz (${(cad[m] || {}).nome || mes[m].nome}): marque na matriz.`);
    }
    const novo = { ...r, [campo]: valor };
    const fin = _concluida(novo) ? (r.fin || _hojeBr()) : '';
    const upd = {
      [`empresas.${id}.${campo}`]: valor, [`empresas.${id}.fin`]: fin,
      [`empresas.${id}.alteradoPor`]: _quem(), [`empresas.${id}.alteradoEm`]: f.serverTimestamp(),
    };
    if (campo === 'pgdas') {
      // tirou o "Sim" de uma PGDAS que a Receita já confirmou = vai retificar: guarda qual declaração está sendo
      // substituída. Assim, mesmo que a analista marque "Sim" de novo à mão, o robô continua até achar a retificadora.
      const rc = r.receita || {};
      if (r.pgdas === 'Sim' && valor !== 'Sim' && rc.st === 'ok' && rc.decl && !r.retifDe) upd[`empresas.${id}.retifDe`] = rc.decl;
      for (const fid of filiaisDe(cad, mes, id)) {
        const nv = { ...mes[fid], pgdas: valor };
        upd[`empresas.${fid}.pgdas`] = valor;
        upd[`empresas.${fid}.fin`] = _concluida(nv) ? (mes[fid].fin || _hojeBr()) : '';
        upd[`empresas.${fid}.alteradoPor`] = `${_quem()} (pela matriz)`;
        upd[`empresas.${fid}.alteradoEm`] = f.serverTimestamp();
      }
    }
    tx.update(ref, upd);
  });
  return { ok: true };
}

// "Marcar todas" da coluna Escrituração concluída: o mesmo valor em várias empresas de uma vez (as que estavam na tela).
// Grava em blocos (limite do Firestore de campos com data do servidor por gravação); a finalização é refeita em cada uma.
async function salvarLote(comp, ids, campo, valor) {
  if (!RE_COMP.test(comp || '')) throw new Error('Competência inválida.');
  if (campo !== 'esc') throw new Error('Só a coluna Escrituração concluída pode ser marcada em lote.');
  valor = String(valor ?? '');
  if (!VALORES.includes(valor)) throw new Error('Valor inválido.');
  const lista = [...new Set((Array.isArray(ids) ? ids : []).map(String))].slice(0, 1000);
  if (!lista.length) throw new Error('Nenhuma empresa para marcar.');
  const { db, f } = _fs();
  const ref = f.doc(db, COL, comp);
  let n = 0;
  for (let i = 0; i < lista.length; i += 150) {
    const bloco = lista.slice(i, i + 150);
    await f.runTransaction(db, async (tx) => {
      const s = await tx.get(ref);
      const mes = s.exists() ? (s.data().empresas || {}) : {};
      const upd = {};
      for (const id of bloco) {
        const r = mes[id];
        if (!r || r[campo] === valor) continue;
        const novo = { ...r, [campo]: valor };
        upd[`empresas.${id}.${campo}`] = valor;
        upd[`empresas.${id}.fin`] = _concluida(novo) ? (r.fin || _hojeBr()) : '';
        upd[`empresas.${id}.alteradoPor`] = `${_quem()} (marcar todas)`;
        upd[`empresas.${id}.alteradoEm`] = f.serverTimestamp();
        n++;
      }
      if (Object.keys(upd).length) tx.update(ref, upd);
    });
  }
  return { ok: true, n };
}

function _exigeAdmin() { if (!_ehAdmin()) throw new Error('Só o Admin pode cadastrar, alterar ou inativar empresas.'); }

// Admin: "não vai retificar" — tira a marca de retificação (o robô deixa de procurar a declaração nova)
async function cancelarRetif(comp, id) {
  _exigeAdmin();
  const { db, f } = _fs();
  await f.updateDoc(f.doc(db, COL, comp), { [`empresas.${id}.retifDe`]: f.deleteField(), [`empresas.${id}.alteradoPor`]: `${_quem()} (sem retificação)`, [`empresas.${id}.alteradoEm`]: f.serverTimestamp() });
  return { ok: true };
}

async function cadastrar(comp, { nome, cnpj, analista, desde }) {
  _exigeAdmin();
  nome = String(nome || '').trim().replace(/\s+/g, ' ').toUpperCase();
  cnpj = String(cnpj || '').replace(/\D/g, '');
  analista = _nomeAn(analista);
  desde = RE_COMP.test(desde || '') ? desde : comp;
  if (!nome) throw new Error('Informe a razão social.');
  if (cnpj && cnpj.length !== 14) throw new Error('CNPJ inválido.');
  if (!analista) throw new Error('Informe a analista responsável.');
  const { db, f } = _fs();
  const refC = f.doc(db, COL, 'cadastro');
  const s = await f.getDoc(refC);
  const cad = s.exists() ? (s.data().empresas || {}) : {};
  const dup = Object.values(cad).find((c) => c.ativa !== false && ((cnpj && c.cnpj === cnpj) || c.nome === nome));
  if (dup) throw new Error(`Essa empresa já está cadastrada (${dup.nome}).`);
  const id = _novoId();
  const ordem = Math.max(-1, ...Object.values(cad).map((c) => c.ordem ?? 0)) + 1;
  const c = { nome, cnpj, analista, desde, ativa: true, ordem, cadastradoPor: _quem() };
  if (s.exists()) await f.updateDoc(refC, { [`empresas.${id}`]: c, analistas: _uneNomes(s.data().analistas, [analista]) });
  else await f.setDoc(refC, { empresas: { [id]: c }, analistas: [analista] });
  if (desde <= comp) {
    await f.setDoc(f.doc(db, COL, comp), { empresas: { [id]: { nome, analista, esc: '', pgdas: '', das: '', obs: '', fin: '' } } }, { merge: true });
  }
  return { ok: true, id };
}

async function alterar(comp, id, { nome, analista, cnpj }) {
  _exigeAdmin();
  const { db, f } = _fs();
  const updC = {}, updM = {};
  if (nome !== undefined) {
    const n = String(nome).trim().replace(/\s+/g, ' ').toUpperCase();
    if (!n) throw new Error('Informe a razão social.');
    updC[`empresas.${id}.nome`] = n; updM[`empresas.${id}.nome`] = n;
  }
  if (analista !== undefined) {
    const a = _nomeAn(analista);
    if (!a) throw new Error('Informe a analista.');
    const sc = await f.getDoc(f.doc(db, COL, 'cadastro'));
    const conhecidas = sc.exists() ? (sc.data().analistas || []) : [];
    if (!conhecidas.some((x) => _chaveAn(x) === _chaveAn(a))) updC.analistas = _uneNomes(conhecidas, [a]);
    updC[`empresas.${id}.analista`] = a; updM[`empresas.${id}.analista`] = a;
  }
  if (cnpj !== undefined) {
    const c = String(cnpj || '').replace(/\D/g, '');
    if (c && c.length !== 14) throw new Error('CNPJ inválido.');
    updC[`empresas.${id}.cnpj`] = c;
  }
  if (!Object.keys(updC).length) return { ok: true };
  await f.updateDoc(f.doc(db, COL, 'cadastro'), updC);
  if (RE_COMP.test(comp || '') && Object.keys(updM).length) await f.updateDoc(f.doc(db, COL, comp), updM);
  return { ok: true };
}

// ---- Importar CNPJs de uma lista (relatório "Cadastro de Empresas" do Domínio, planilha ou CSV) — só o Admin.
// Preenche apenas o CNPJ das empresas JÁ cadastradas no Fechamento e que estão sem CNPJ, quando a razão social bate
// exatamente (sem acento, pontuação e LTDA/ME/EPP/EIRELI…). Não cadastra empresa nova e não troca CNPJ já informado.
// Mesmo nome com vários CNPJs: usa a matriz (/0001) só se todos forem da mesma raiz; raízes diferentes → Verificar.
const _FORA = new Set(['LTDA', 'ME', 'EPP', 'EIRELI', 'SLU', 'SA', 'MEI', 'EI', 'LTDAME', 'LTDAEPP']);
function _nomeChave(n, tira) {
  let t = String(n || '').toUpperCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/&/g, ' E ')
    .replace(/\bS\s*\/\s*A\b/g, 'SA').replace(/[^A-Z0-9]+/g, ' ').trim().split(/\s+/).filter(Boolean);
  if (tira) { while (t.length > 1 && _FORA.has(t[t.length - 1])) t.pop(); }
  return t.join(' ');
}
async function previaCnpjs(lista) {
  _exigeAdmin();
  const { db, f } = _fs();
  const s = await f.getDoc(f.doc(db, COL, 'cadastro'));
  const cad = s.exists() ? (s.data().empresas || {}) : {};
  const porNome = new Map(), porNome2 = new Map();
  for (const e of lista || []) {
    const c = String(e.cnpj || '').replace(/\D/g, ''); if (c.length !== 14) continue;
    for (const [m, k] of [[porNome, _nomeChave(e.nome, false)], [porNome2, _nomeChave(e.nome, true)]]) {
      if (!m.has(k)) m.set(k, new Map()); m.get(k).set(c, e.nome);
    }
  }
  const usados = new Set(Object.values(cad).map((c) => c.cnpj).filter(Boolean));
  const out = { preencher: [], diferente: [], verificar: [], naoAchou: [], jaIgual: 0, totalLista: (lista || []).length };
  for (const [id, c] of Object.entries(cad)) {
    if (c.ativa === false) continue;
    const opc = porNome.get(_nomeChave(c.nome, false)) || porNome2.get(_nomeChave(c.nome, true));
    if (!opc) {
      // "EMPRESA LTDA (02)" / "EMPRESA - FL 1": a lista tem o nome sem o número — mostra os CNPJs, mas não escolhe
      const base = String(c.nome || '').replace(/\s*(\(\s*\d+\s*\)|[-–]\s*(FL|FILIAL)\s*\d+)\s*$/i, '');
      const quase = base !== c.nome && (porNome.get(_nomeChave(base, false)) || porNome2.get(_nomeChave(base, true)));
      if (!c.cnpj && quase) out.verificar.push({ id, nome: c.nome, opcoes: [...quase.keys()].sort(), motivo: 'O nome tem número de filial; escolha o CNPJ pelo ✎ da empresa.' });
      else if (!c.cnpj) out.naoAchou.push({ id, nome: c.nome });
      continue;
    }
    const cnpjs = [...opc.keys()];
    let esc = null;
    if (cnpjs.length === 1) esc = cnpjs[0];
    else if (new Set(cnpjs.map((x) => x.slice(0, 8))).size === 1) esc = cnpjs.find((x) => x.slice(8, 12) === '0001') || null;
    if (c.cnpj) {
      if (cnpjs.includes(c.cnpj)) out.jaIgual++;
      else out.diferente.push({ id, nome: c.nome, atual: c.cnpj, lista: cnpjs });
      continue;
    }
    if (!esc) { out.verificar.push({ id, nome: c.nome, opcoes: cnpjs, motivo: 'Mesmo nome com CNPJs de raízes diferentes na lista.' }); continue; }
    if (usados.has(esc)) { out.verificar.push({ id, nome: c.nome, opcoes: [esc], motivo: 'Esse CNPJ já está em outra empresa do Fechamento.' }); continue; }
    out.preencher.push({ id, nome: c.nome, cnpj: esc, nomeLista: opc.get(esc), filiais: cnpjs.length - 1 });
  }
  const ord = (a, b) => a.nome.localeCompare(b.nome, 'pt-BR');
  out.preencher.sort(ord); out.verificar.sort(ord); out.naoAchou.sort(ord); out.diferente.sort(ord);
  return out;
}
async function aplicarCnpjs(pares) {
  _exigeAdmin();
  const { db, f } = _fs();
  const ref = f.doc(db, COL, 'cadastro');
  const s = await f.getDoc(ref);
  const cad = s.exists() ? (s.data().empresas || {}) : {};
  const upd = {};
  for (const { id, cnpj } of pares || []) {
    const c = String(cnpj || '').replace(/\D/g, '');
    if (!cad[id] || cad[id].cnpj || c.length !== 14) continue;          // nunca troca CNPJ já informado
    upd[`empresas.${id}.cnpj`] = c;
  }
  if (Object.keys(upd).length) await f.updateDoc(ref, upd);
  return { ok: true, gravados: Object.keys(upd).length };
}

// Inativa a empresa NO mês aberto: ela continua nesse mês (para terminar o fechamento) e some a partir do próximo.
async function inativar(comp, id) {
  _exigeAdmin();
  if (!RE_COMP.test(comp || '')) throw new Error('Competência inválida.');
  const { db, f } = _fs();
  const saida = _prox(comp);
  await f.updateDoc(f.doc(db, COL, 'cadastro'), { [`empresas.${id}.ativa`]: false, [`empresas.${id}.saida`]: saida, [`empresas.${id}.inativadaPor`]: _quem() });
  // meses seguintes que já tenham sido abertos
  const hoje = new Date();
  const limite = `${hoje.getFullYear() + 1}-${String(hoje.getMonth() + 1).padStart(2, '0')}`;
  for (let c = saida; c <= limite; c = _prox(c)) {
    const ref = f.doc(db, COL, c);
    const sn = await f.getDoc(ref);
    if (sn.exists() && (sn.data().empresas || {})[id]) await f.updateDoc(ref, { [`empresas.${id}`]: f.deleteField() });
  }
  return { ok: true, saida };
}

// Desfaz a inativação: volta a entrar nos próximos meses.
async function reativar(comp, id) {
  _exigeAdmin();
  const { db, f } = _fs();
  await f.updateDoc(f.doc(db, COL, 'cadastro'), { [`empresas.${id}.ativa`]: true, [`empresas.${id}.saida`]: f.deleteField() });
  return { ok: true };
}

// ------------------------------------------------------------------ analistas (só o Admin)
async function analistaNova(nome) {
  _exigeAdmin();
  const n = _nomeAn(nome).slice(0, 40);
  if (n.length < 2) throw new Error('Informe o nome da analista.');
  const { db, f } = _fs();
  const ref = f.doc(db, COL, 'cadastro');
  const s = await f.getDoc(ref);
  const d = s.exists() ? s.data() : {};
  const atual = _uneNomes(d.analistas, Object.values(d.empresas || {}).filter((c) => c.ativa !== false).map((c) => c.analista));
  const ja = atual.find((x) => _chaveAn(x) === _chaveAn(n));
  if (ja) throw new Error(`${ja} já está cadastrada.`);
  const nova = _uneNomes(atual, [n]);
  if (s.exists()) await f.updateDoc(ref, { analistas: nova }); else await f.setDoc(ref, { empresas: {}, analistas: nova });
  return { ok: true, nome: n };
}

// Tira da lista. Só se não houver empresa ativa com ela no cadastro (troque a analista das empresas antes).
async function analistaRemover(nome) {
  _exigeAdmin();
  const { db, f } = _fs();
  const ref = f.doc(db, COL, 'cadastro');
  const s = await f.getDoc(ref);
  if (!s.exists()) return { ok: true };
  const d = s.data(); const k = _chaveAn(nome);
  const usando = Object.values(d.empresas || {}).filter((c) => c.ativa !== false && _chaveAn(c.analista) === k);
  if (usando.length) throw new Error(`${_nomeAn(nome)} ainda é responsável por ${usando.length} empresa(s). Troque a analista delas antes de remover.`);
  await f.updateDoc(ref, { analistas: (d.analistas || []).filter((x) => _chaveAn(x) !== k) });
  return { ok: true };
}

module.exports = { previaCnpjs, aplicarCnpjs, analistaNova, analistaRemover, abrir, ouvir, parar, salvar, salvarLote, cadastrar, alterar, inativar, reativar, cancelarRetif, matrizDe, filiaisDe };
