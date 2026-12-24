// 2.6.11 — Aviso de descontinuação programada: o Admin liga em Usuários (data prevista ou "em breve", mensagem extra e
// quem vê); a equipe vê a faixa no topo e a janela uma vez por dia. Não bloqueia ninguém — o bloqueio continua sendo o
// botão Descontinuar. Guardado em config_equipe/aviso_descontinuacao (leitura: equipe ativa · gravação: só Admin).
const auth = require('./auth');

const DOC = ['config_equipe', 'aviso_descontinuacao'];
let _unsub = null;
let _ultimo = null;

const _fs = () => ({ db: auth.db(), f: auth.fsMod() });

function _paraMim(d) {
  const s = auth.sessao();
  if (!d || d.ativo !== true || !s) return null;
  if (d.alvo === 'usuarios' && !(Array.isArray(d.uids) && d.uids.includes(s.uid)) && s.perfil !== 'admin') return null;
  return { data: /^\d{4}-\d{2}-\d{2}$/.test(d.data || '') ? d.data : '', msg: String(d.msg || '').slice(0, 300), alvo: d.alvo === 'usuarios' ? 'usuarios' : 'todos',
    uids: s.perfil === 'admin' ? (d.uids || []) : [], em: d.em || '', admin: s.perfil === 'admin', paraEquipe: d.alvo !== 'usuarios' || (d.uids || []).includes(s.uid) };
}

// acompanha o aviso em tempo real e manda para a tela (null = sem aviso)
function vigiar(envia) {
  parar();
  const s = auth.sessao();
  if (!s || s.offline) return;
  const { db, f } = _fs();
  if (!db || !f) return;
  _unsub = f.onSnapshot(f.doc(db, ...DOC), (snap) => {
    _ultimo = _paraMim(snap.exists() ? snap.data() : null);
    envia(_ultimo);
  }, () => {});
}
function parar() { if (_unsub) { try { _unsub(); } catch (_) {} _unsub = null; } }
function atual() { return _ultimo; }

function _exigeAdmin() {
  const s = auth.sessao();
  if (!s || s.perfil !== 'admin') throw new Error('Só o Admin liga o aviso de descontinuação.');
  return s;
}

async function salvar(o = {}) {
  const s = _exigeAdmin();
  const data = String(o.data || '');
  if (data && !/^\d{4}-\d{2}-\d{2}$/.test(data)) throw new Error('Data inválida.');
  if (data && data < new Date().toISOString().slice(0, 10)) throw new Error('A data prevista já passou.');
  const alvo = o.alvo === 'usuarios' ? 'usuarios' : 'todos';
  const uids = alvo === 'usuarios' ? [...new Set((o.uids || []).map(String))].slice(0, 200) : [];
  if (alvo === 'usuarios' && !uids.length) throw new Error('Marque pelo menos um usuário.');
  const { db, f } = _fs();
  await f.setDoc(f.doc(db, ...DOC), { ativo: true, data, msg: String(o.msg || '').trim().slice(0, 300), alvo, uids,
    em: new Date().toISOString(), por: s.nome || s.email || '' });
  return { ok: true };
}

async function remover() {
  const s = _exigeAdmin();
  const { db, f } = _fs();
  await f.setDoc(f.doc(db, ...DOC), { ativo: false, em: new Date().toISOString(), por: s.nome || s.email || '' });
  return { ok: true };
}

module.exports = { vigiar, parar, atual, salvar, remover };
