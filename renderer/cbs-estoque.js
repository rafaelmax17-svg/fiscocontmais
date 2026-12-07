'use strict';
// Crédito presumido de CBS sobre o estoque de 31/12/2026 (LC 214/2025, art. 381 · Decreto 12.955/2026, arts. 605 a 613 · F150 da NT 13/2026).
// O cálculo é do núcleo (python/credito_estoque_cbs.py); aqui só a seleção dos arquivos, as escolhas dos itens "para conferir" e as exportações.
(function () {
  const CE = { inv: '', speds: [], xmls: [], ajustes: {}, res: null };
  const e = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fm = (v) => 'R$ ' + Number(v || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nome = (p) => String(p || '').split(/[\\/]/).pop();
  const COD = {
    1: '1 · nacionais, regime cumulativo', 2: '2 · importados, regime cumulativo', 3: '3 · nacionais, regime misto', 4: '4 · importados, regime misto',
    5: '5 · monofásico/ST · medicamentos (Lei 10.147, art. 1º, I)', 6: '6 · monofásico/ST · veículos, autopeças, pneus', 7: '7 · monofásico/ST · motocicletas', 8: '8 · monofásico/ST · cigarros',
  };

  function init() {
    const api = window.fiscocont && window.fiscocont.cbsest;
    if (!api || !document.getElementById('btnCeInv')) return;
    const $ = (s) => document.querySelector(s);
    const sel = () => {
      const el = $('#ceSel');
      el.hidden = !CE.inv && !CE.speds.length && !CE.xmls.length;
      el.innerHTML = [CE.inv ? `<span>Inventário · ${e(nome(CE.inv))}</span>` : '',
        CE.speds.length ? `<span>SPED · ${CE.speds.length === 1 ? e(nome(CE.speds[0])) : CE.speds.length + ' arquivos'}</span>` : '',
        CE.xmls.length ? `<span>XMLs · ${CE.xmls.length === 1 ? e(nome(CE.xmls[0])) : CE.xmls.length + ' itens'}</span>` : ''].join(' ');
      $('#btnCeCalc').disabled = !CE.inv;
      $('#ceMistoBox').style.display = $('#ceRegime').value === 'real' ? '' : 'none';
    };
    const pega = async (tipo, alvo, btn) => {
      const r = await api.pick(tipo);
      if (!r || r.canceled || !r.paths) return;
      if (alvo === 'inv') CE.inv = r.paths[0]; else CE[alvo] = r.paths;
      if (btn) { $(btn).classList.add('ok'); if (alvo === 'xmls') ['#btnCeXmlPasta', '#btnCeXmlArq'].filter((b) => b !== btn).forEach((b) => $(b).classList.remove('ok')); }
      CE.ajustes = {};
      sel();
    };
    $('#btnCeInv').addEventListener('click', () => pega('inv', 'inv', '#btnCeInv'));
    $('#btnCeSped').addEventListener('click', () => pega('sped', 'speds', '#btnCeSped'));
    $('#btnCeXmlPasta').addEventListener('click', () => pega('xpasta', 'xmls', '#btnCeXmlPasta'));
    $('#btnCeXmlArq').addEventListener('click', () => pega('xarq', 'xmls', '#btnCeXmlArq'));
    $('#ceRegime').addEventListener('change', () => { CE.ajustes = {}; sel(); });
    $('#btnCeCalc').addEventListener('click', () => calcular());

    async function calcular() {
      if (!CE.inv) return;
      overlay(true, 'Lendo o inventário e as compras de cada item…');
      try {
        const r = await api.calcular({ inventario: CE.inv, speds: CE.speds, xmls: CE.xmls, regime: $('#ceRegime').value,
          misto: $('#ceRegime').value === 'real' ? Number($('#ceMisto').value) || 0 : 0, cst: $('#ceCst').value, ajustes: CE.ajustes });
        overlay(false);
        if (!r || r.error) { toast((r && r.error) || 'Falha no cálculo.', true); return; }
        CE.res = r.res;
        $('#ceVazio').hidden = true;
        const fr = $('#ceFrame'); fr.hidden = false; fr.srcdoc = r.html;
        ['#btnCeXlsx', '#btnCePdf', '#btnCeF150'].forEach((b) => { $(b).disabled = false; });
        $('#btnCeF150').disabled = !(r.res.f150 || []).length;
        conferir();
        toast(`Crédito presumido: ${fm(r.res.credito_total)} (${fm(r.res.credito_mes)} por mês)`
          + (r.res.conferir_itens ? ` · ${r.res.conferir_itens} item(ns) para conferir` : ''));
      } catch (ex) { overlay(false); toast('Falha: ' + ex.message, true); }
    }

    // grupos "para conferir": a equipe decide incluir (com o código do F150) ou excluir; pendente fica fora do cálculo
    function conferir() {
      const box = $('#ceConf');
      const lista = (CE.res && CE.res.conferir) || [];
      if (!lista.length) { box.hidden = true; box.innerHTML = ''; return; }
      const real = CE.res.regime === 'real';
      const cods = real ? [3, 4, 5, 6, 7, 8] : [1, 2, 5, 6, 7, 8];
      box.hidden = false;
      box.innerHTML = `<div class="ce-cf"><div class="ce-cfh"><b>Para conferir</b><span>Estes itens estão fora do cálculo até você decidir. Escolha o enquadramento de cada grupo e recalcule.</span></div>
        ${lista.map((c) => `<div class="ce-cfl"><div><b>${e(c.motivo)}</b><small>${c.itens} ite${c.itens === 1 ? 'm' : 'ns'} · ${fm(c.valor)}${c.exemplo ? ' · ex.: ' + e(c.exemplo) : ''}${c.sugestao ? ` · sugestão: código ${e(c.sugestao)}` : ''}</small></div>
          <select data-k="${e(c.chave)}"><option value="">Pendente (fora do cálculo)</option><option value="fora"${CE.ajustes[c.chave] === 'fora' ? ' selected' : ''}>Sem direito (excluir)</option>
          ${cods.map((n) => `<option value="${n}"${String(CE.ajustes[c.chave]) === String(n) ? ' selected' : ''}>Incluir · código ${e(COD[n])}</option>`).join('')}</select></div>`).join('')}
        <div class="ce-cfb"><button class="act adm-go" id="btnCeRecalc">Recalcular com as escolhas</button></div></div>`;
      box.querySelectorAll('select[data-k]').forEach((s) => s.addEventListener('change', () => {
        if (s.value) CE.ajustes[s.dataset.k] = s.value; else delete CE.ajustes[s.dataset.k];
      }));
      $('#btnCeRecalc').addEventListener('click', () => calcular());
    }

    const exp = async (formato) => {
      if (formato === 'xlsx' || formato === 'pdf') overlay(true, formato === 'xlsx' ? 'Montando a memória de cálculo…' : 'Gerando o PDF…');
      const r = await api.exportar({ formato });
      overlay(false);
      if (!r || r.canceled) return;
      if (r.error) { toast(r.error, true); return; }
      toast(formato === 'xlsx' ? 'Excel salvo.' : formato === 'pdf' ? 'PDF salvo.' : formato === 'f150' ? 'F150 salvo em texto.' : 'HTML salvo.');
    };
    $('#btnCeXlsx').addEventListener('click', () => exp('xlsx'));
    $('#btnCePdf').addEventListener('click', () => exp('pdf'));
    $('#btnCeF150').addEventListener('click', () => exp('f150'));
    sel();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
