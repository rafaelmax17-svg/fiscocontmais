'use strict';
// Lançamento do ICMS Antecipado (DARE 1658 pago) no Domínio Escrita Fiscal — roda electron/dominio_robo.ps1 no PowerShell
// do Windows. O script usa só o teclado e confere cada passo lendo a tela (OCR do Windows); manda eventos "@@{json}" no stdout.
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

let _proc = null;
const rodando = () => !!_proc;

const MES = ['JAN', 'FEV', 'MAR', 'ABR', 'MAI', 'JUN', 'JUL', 'AGO', 'SET', 'OUT', 'NOV', 'DEZ'];
const _soNum = (s) => String(s || '').replace(/\D/g, '');
const _valor = (n) => (Math.round((Number(n) || 0) * 100) / 100).toFixed(2).replace('.', ',');
// palavras do nome da empresa que identificam a empresa no cabeçalho do Domínio
const _GEN = new Set(['LTDA', 'EIRELI', 'EPP', 'COMERCIO', 'COMERCIAL', 'INDUSTRIA', 'SERVICOS', 'SERVICO', 'EMPRESA', 'BRASIL', 'DISTRIBUIDORA', 'TRANSPORTES', 'IMPORTACAO', 'EXPORTACAO', 'FILIAL', 'MATRIZ']);
function palavras(nome) {
  const t = String(nome || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toUpperCase().split(/[^A-Z0-9]+/);
  return t.filter((w) => w.length >= 4 && !_GEN.has(w)).slice(0, 3);
}

// itens: [{ nr, parc, pagoEm 'dd/mm/aaaa', valorN }]
function montarItens(itens) {
  return itens.map((x) => {
    const m = String(x.pagoEm || '').match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (!m) throw new Error(`DARE ${x.nr}: data de pagamento inválida (${x.pagoEm || 'vazia'}).`);
    const nr = _soNum(x.nr);
    if (!nr) throw new Error('DARE sem número.');
    if (!(Number(x.valorN) > 0)) throw new Error(`DARE ${nr}: valor inválido.`);
    return { nr, parc: x.parc || '00', data: x.pagoEm, data8: m[1] + m[2] + m[3], valor: _valor(x.valorN), obs: `DARE ICMS Antecipado n. ${nr}` };
  });
}

// opc: { itens, mes 'AAAAMM', empresa, teste, ignorarEmpresa }; aoEvento(ev) recebe cada evento do script
function lancar(opc, aoEvento) {
  if (process.platform !== 'win32') return Promise.reject(new Error('O lançamento no Domínio só funciona no Windows.'));
  if (_proc) return Promise.reject(new Error('Já tem um lançamento no Domínio em andamento.'));
  const m = String(opc.mes || '').match(/^(\d{4})(\d{2})$/);
  if (!m) return Promise.reject(new Error('Período inválido.'));
  const itens = montarItens(opc.itens || []);
  if (!itens.length) return Promise.reject(new Error('Nenhum DARE para lançar.'));
  const cfg = { itens, competencia: `${MES[+m[2] - 1]}/${m[1]}`, mm: m[2], ano: m[1], palavras: palavras(opc.empresa), teste: !!opc.teste, ignorarEmpresa: !!opc.ignorarEmpresa, pastaErro: opc.pastaErro || '' };
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'fc_dom_'));
  const ps1 = path.join(dir, 'dominio_robo.ps1'), ent = path.join(dir, 'entrada.json');
  const src = fs.readFileSync(path.join(__dirname, 'dominio_robo.ps1'), 'utf-8').replace(/^﻿/, '');
  fs.writeFileSync(ps1, '﻿' + src, 'utf-8');   // PowerShell 5.1 só lê acentos com BOM
  fs.writeFileSync(ent, JSON.stringify(cfg), 'utf-8');
  return new Promise((resolve) => {
    const evs = [];
    let buf = '', err = '';
    const p = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-STA', '-File', ps1, '-Entrada', ent], { windowsHide: true });
    _proc = p;
    const linha = (l) => {
      if (!l.startsWith('@@')) return;
      let ev; try { ev = JSON.parse(l.slice(2)); } catch (_) { return; }
      evs.push(ev);
      try { aoEvento && aoEvento(ev); } catch (_) {}
    };
    p.stdout.on('data', (d) => { buf += d.toString('utf-8'); let k; while ((k = buf.indexOf('\n')) >= 0) { linha(buf.slice(0, k).replace(/\r$/, '')); buf = buf.slice(k + 1); } });
    p.stderr.on('data', (d) => { err += d.toString('utf-8'); });
    let feito = false;
    const fim = (code) => {
      if (feito) return; feito = true;
      if (buf) linha(buf.trim());
      _proc = null;
      fs.rm(dir, { recursive: true, force: true }, () => {});
      const ult = evs.filter((e) => e.tipo === 'erro').pop();
      resolve({
        code, eventos: evs,
        gravados: evs.filter((e) => e.tipo === 'gravado'),
        duvida: evs.filter((e) => e.tipo === 'duvida'),
        conferido: evs.some((e) => e.tipo === 'conferido'),
        fim: evs.some((e) => e.tipo === 'fim'),
        erro: ult ? ult.erro : (code !== 0 && !evs.some((e) => e.tipo === 'fim') ? (err.trim().split(/\r?\n/).slice(-3).join(' ') || `o lançamento parou (código ${code})`) : ''),
        motivo: ult ? ult.motivo || '' : '',
        tela: ult ? String(ult.tela || '').slice(0, 4000) : '',
        imagem: ult ? ult.imagem || '' : '',
      });
    };
    p.on('error', (e) => { err += String(e.message || e); fim(-1); });
    p.on('close', fim);
  });
}

function parar() { if (_proc) { try { _proc.kill(); } catch (_) {} } return { ok: true }; }

module.exports = { lancar, parar, rodando, palavras, montarItens };
