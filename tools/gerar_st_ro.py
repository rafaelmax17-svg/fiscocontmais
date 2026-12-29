# -*- coding: utf-8 -*-
"""Gera python/st_ro_dados.py a partir do texto do RICMS/RO, Anexo VI, Parte 2 (Produtos sujeitos à ST).

Uso:  pdftotext -layout ANEXO-VI---ST---Consolid.-ate-Dec.-31963-26.pdf anexo6.txt
      python tools/gerar_st_ro.py anexo6.txt "Dec. 31.963/26"

Regras (pedido do Rafael: sempre descartar o que está revogado e as redações anteriores):
  • só a Parte 2 (entre "PARTE 2" e "PARTE 3");
  • cada TABELA vale só na versão atual: os blocos "Redação anterior / Redação original: TABELA ..." são ignorados;
  • tabela inteira "REVOGADA" (ex.: XX eletrônicos, XXI rações) fica fora;
  • item cuja célula começa com "REVOGADO PELO DEC. ..." vai para REVOGADOS (com a data de efeitos), não para a lista vigente;
  • quando o mesmo CEST aparece mais de uma vez na tabela (redação atual + original/anterior), vale SÓ a primeira (a atual):
    se ela está revogada, o CEST é revogado; se vigente, as seguintes marcam DUPLICADO para conferência da MVA.
"""
import re
import sys
import json


def _data(t):
    p = re.split(r'[./]', t.replace('º', '').strip('. '))
    if len(p) != 3 or not all(x.isdigit() for x in p):
        return None
    d, m, y = (int(x) for x in p)
    return (y + 2000 if y < 100 else y, m, d)


def _reincluido(cel):
    """O texto "REVOGADO PELO ..." pode ser de uma redação anterior que caiu na célula (ex.: 17.016.01: revogado em 01.04.19 e
    incluído de novo pelo Dec. 29048/24, efeitos a partir de 12.01.24). Vigente só se uma NR/AC escrita DEPOIS do "REVOGADO"
    tem efeitos posteriores a todas as revogações da célula."""
    cel = re.sub(r'\s+', ' ', cel)
    rv = [(m.start(), _data(m.group(1))) for m in re.finditer(r'REVOGAD\w*\s+PEL\w*\s+\S+.{0,40}?EFEITOS\s+A\s+PARTIR\s+D[EO]\s+([0-9º./]+)', cel)]
    nr = [(m.start(), _data(m.group(1))) for m in re.finditer(r'(?:NR\s+DADA|AC)\s+PEL\w*\s+.{0,40}?EFEITOS\s+A\s+PARTIR\s+D[EO]\s+([0-9º./]+)', cel)]
    rv = [x for x in rv if x[1]]
    if not rv:
        return False
    depois = [d for p, d in nr if d and p > rv[0][0]]
    return bool(depois and max(depois) > max(d for _, d in rv))


def gerar(texto, versao):
    T = texto.split('\n')
    ini = next(i for i, l in enumerate(T) if l.strip() == 'PARTE 2')
    fim = next(i for i, l in enumerate(T) if i > ini and l.strip() == 'PARTE 3')
    T = T[ini:fim]
    H = []
    for i, l in enumerate(T):
        m = re.match(r'^\s*(?:Reda\S+\s+(?:anterior|original)\s*:?\s*)?TABELA\s+([IVXL]+)\s*$', l, re.I)
        if m:
            velha = any(re.search(r'Reda\S+\s+(anterior|original)', T[k], re.I) for k in range(max(0, i - 3), i + 1))
            nome = next((T[k].strip() for k in range(i + 1, min(i + 4, len(T))) if T[k].strip()), '')
            H.append((i, m.group(1), velha, nome))
    CEST = re.compile(r'(?<![\d.])(\d{2}\.\d{3}\.\d{2})(?![\d.])')
    NCM = re.compile(r'(?<![\d.,%/º])(\d{4}(?:\.\d{1,2}){0,2}|\d{2}\.\d{2})(?![\d,%/º]|\.\d)')
    SKIP = re.compile(r'\b(Dec|DEC|Conv|CONV|Prot|PROT)\.|\bDecreto\b|\bLei\b|\bLEI\b|\b[Ee]feitos\b|\bEFEITOS\b|D\.O\.E')
    vig, rev, dup, vistos = {}, [], set(), set()
    tabelas = {}
    for k, (a, tab, velha, nome) in enumerate(H):
        b = H[k + 1][0] if k + 1 < len(H) else len(T)
        if velha or tab == 'I':
            continue
        L = T[a:b]
        tab_revogada = any('REVOGADA' in x.upper() for x in L[:6])
        tabelas[tab] = {'nome': nome.capitalize() if nome.isupper() else nome, 'revogada': tab_revogada}
        # âncora = CEST da COLUNA da tabela (seguido do NCM ou da MVA, ou sozinho no fim da linha). CEST citado no texto
        # ("exceto os classificados no CEST 03.010.00 e 03.011.01") não é âncora — senão as células se partem errado e um
        # item REVOGADO pode ficar como vigente (ex.: 03.011.01 e 03.012.00, revogados pelo Dec. 28385/23).
        def _ancora(j, x, m):
            antes, depois = x[:m.start()], x[m.end():]
            if re.match(r'\s*[(;]', depois):     # "03.011.01 (NR dada pelo…" / "26.001.01;" = citação no texto
                return False
            if re.match(r'\s+(\d{4}(\.\d{1,2}){0,2}|\d{1,3}(,\d+)?\s*%)', depois) or re.search(r'\d{1,3}(,\d+)?\s*%', depois):
                return True                     # seguido do NCM ou da MVA (na mesma linha): é a coluna CEST
            if not re.match(r'\s*$', depois):
                return False
            # CEST no fim da linha: só é âncora se não for continuação de citação ("…no CEST 03.010.00 e 03.011.01")
            if re.search(r'(\bCEST|\be|\bno|\bnos|,|\ba|\bclassificad\S*)\s*$', antes):
                return False
            if not antes.strip():
                ant = next((L[k] for k in range(j - 1, max(j - 3, -1), -1) if L[k].strip()), '')
                if re.search(r'(\bCEST|\be|\bno|\bnos|,|\bclassificad\S*)\s*$', ant.strip()):
                    return False
            return True
        anc = [(j, m.group(1)) for j, x in enumerate(L) for m in CEST.finditer(x) if _ancora(j, x, m)]
        for q, (j, c) in enumerate(anc):
            lo = (anc[q - 1][0] + j) // 2 + 1 if q else 0
            hi = (j + anc[q + 1][0]) // 2 if q + 1 < len(anc) else len(L) - 1
            if q + 1 < len(anc) and anc[q + 1][0] == j:
                hi = j
            if q and anc[q - 1][0] == j:
                lo = j
            ncms = []
            for x in L[lo:hi + 1]:
                if SKIP.search(x):
                    # linha da célula com "(NR dada pelo Dec. …": o texto é pulado, mas a coluna do NCM logo depois do CEST
                    # vale (antes ficavam sem NCM: 20.025.00 higiene bucal, 20.058.00 escovas de dentes…)
                    mc = CEST.search(x)
                    if not mc:
                        continue
                    col = x[mc.end():].split('%')[0]
                    col = re.sub(r'\s\d{1,3}(,\d+)?\s*$', ' ', col)
                    for m in NCM.finditer(col):
                        v = m.group(1).replace('.', '')
                        if 4 <= len(v) <= 8 and '.' in m.group(1):
                            ncms.append(v)
                    continue
                # o nº do item na 1ª coluna ("44.21", "4.0") não é NCM; nem número do texto ("superior a 1000 cm³")
                x2 = re.sub(r'^\s{0,10}\d{1,3}(?:\.\d{1,2})?(?=\s{2,})', ' ', CEST.sub(' ', x))
                for m in NCM.finditer(x2):
                    tok = m.group(1)
                    if '.' not in tok and (re.search(r'\b(a|de|até) $', x2[:m.start()]) or re.match(r'\s*cm', x2[m.end():])):
                        continue
                    v = tok.replace('.', '')
                    if 4 <= len(v) <= 8:
                        ncms.append(v)
            ini_cel = anc[q - 1][0] + 1 if q else 0
            if q and anc[q - 1][0] == j:
                ini_cel = j
            cel = ' '.join(L[ini_cel:j + 1]).upper()
            ext = ' '.join(L[ini_cel:hi + 1]).upper()          # a NR pode vir logo abaixo da linha do CEST
            revogado = tab_revogada or ('REVOGAD' in cel and not _reincluido(ext))
            mva = re.findall(r'(\d{1,3}(?:,\d{1,2})?)\s*%', L[j])
            item = {'cest': c, 'tab': tab, 'ncm': sorted(set(ncms)), 'mva': mva[0] if mva else ''}
            # a 1ª vez que o CEST aparece na tabela é a redação ATUAL; as seguintes são "Redação original/anterior" do
            # mesmo item. Se a atual diz "REVOGADO", o CEST está revogado — a redação antiga logo abaixo não o ressuscita
            # (antes ficavam vigentes por engano: 03.006.00, 03.010.00, 03.011.00, 03.015.00, 03.016.00, 03.022.00…).
            if c in vistos:
                if c in vig:
                    dup.add(c)
                continue
            vistos.add(c)
            if revogado:
                mm = re.findall(r'EFEITOS\s+A\s+PARTIR\s+D[EO]\s+([0-9º./]+)', cel)
                item['revogado_em'] = mm[-1].rstrip('.') if mm else ''
                rev.append(item)
            else:
                vig[c] = item
    return {'versao': versao, 'tabelas': tabelas, 'vigentes': vig, 'revogados': rev, 'duplicados': sorted(dup)}


if __name__ == '__main__':
    d = gerar(open(sys.argv[1], encoding='utf-8').read(), sys.argv[2] if len(sys.argv) > 2 else '')
    out = ('# -*- coding: utf-8 -*-\n# GERADO por tools/gerar_st_ro.py — não editar à mão.\n'
           f'# Fonte: RICMS/RO (Dec. 22.721/2018), Anexo VI, Parte 2 — texto consolidado até o {d["versao"]}.\n'
           '# Revogados e redações anteriores ficam fora de VIGENTES. Tabela XXVI = só venda porta a porta.\n'
           f'VERSAO = {d["versao"]!r}\nTABELAS = {json.dumps(d["tabelas"], ensure_ascii=False)}\n'
           f'VIGENTES = {json.dumps(d["vigentes"], ensure_ascii=False, indent=0)}\n'
           f'REVOGADOS = {json.dumps(d["revogados"], ensure_ascii=False, indent=0)}\n'
           f'DUPLICADOS = {json.dumps(d["duplicados"])}\n').replace(': true', ': True').replace(': false', ': False')
    open('python/st_ro_dados.py', 'w', encoding='utf-8').write(out)
    print(len(d['vigentes']), 'vigentes ·', len(d['revogados']), 'revogados ·', len(d['duplicados']), 'duplicados ·',
          sum(1 for v in d['vigentes'].values() if not v['ncm']), 'sem NCM')
