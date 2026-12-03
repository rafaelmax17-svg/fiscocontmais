# -*- coding: utf-8 -*-
"""Zips do mês na pasta do cliente (pedido do Rafael, 17/11/2026).

Para cada tipo de documento, um zip de XML e outro de PDF na pasta  <Empresa>\\Relatórios\\<AAAA>\\<mês>:
    "NFe Entradas 102026 - XML.zip", "NFe Entradas 102026 - PDF.zip", "NFC-e Saidas 102026 - XML.zip"…
Se o zip já existe, junta: o que já estava continua, o que é novo entra (mesmo nome com tamanho diferente é trocado;
nota que virou ".CANCELADA" tira a versão normal). Grava num arquivo temporário e troca no fim, para o zip nunca
ficar pela metade no drive.

    python fiscal_core.py publicar-zip --entrada lista.json --json r.json
    lista.json = [{"origem": "<pasta>", "zip": "<arquivo.zip>"}, {"copiar": "<arquivo>", "para": "<arquivo>"}]
"""
import json
import os
import re
import shutil
import zipfile

# "<chave>-procNFe (20261128-101500).xml": cópia da mesma nota criada antes da 2.5.12 — fica só a versão sem a data
_RX_COPIA = re.compile(r'(^|/)\d{44}-[^/]* \(\d{8}-\d{6}\)\.xml$', re.I)


def _arquivos(origem):
    out = {}
    for raiz, _dirs, nomes in os.walk(origem):
        for n in nomes:
            if n.startswith('~$') or n.lower().endswith(('.tmp', '.part')):
                continue
            c = os.path.join(raiz, n)
            out[os.path.relpath(c, origem).replace(os.sep, '/')] = c
    return out


# ---------------------------------------------------------------------------------------------- filtro por CNPJ
# Matriz e filial com a mesma razão social dividem a pasta do cliente (e, em computadores que juntaram os zips antigos,
# a pasta de trabalho). Com o CNPJ, só entra no zip / na cópia de trabalho o que é DESTE CNPJ:
#   NF-e/NFC-e Saídas → emitente · NF-e Entradas → destinatário · CT-e Entradas e NFS-e → o CNPJ aparece no documento.
# Evento e PDF seguem a nota pela chave (PDF sem chave no nome fica).
_RX_ID = re.compile(r'Id="[A-Za-z]{2,4}(\d{44,50})"')
_RX_CH = re.compile(r'(\d{44,50})')


def _cnpj_bloco(txt, tag):
    m = re.search(rf'<(?:\w+:)?{tag}\b[^>]*>(.*?)</(?:\w+:)?{tag}>', txt, re.S)
    if not m:
        return ''
    c = re.search(r'<(?:\w+:)?(?:CNPJ|CPF)>(\d+)<', m.group(1))
    return c.group(1) if c else ''


def _evento_chave(txt):
    m = re.search(r'<(?:\w+:)?(?:chNFe|chCTe|chNFSe)>(\d{44,50})<', txt)
    return m.group(1) if m else ''


def _nota(txt, cnpj, sub):
    """-> (chave, é da empresa) para um XML de nota; (chave, None) para evento; ('', None) se não reconhece."""
    m = _RX_ID.search(txt)
    if not m or re.search(r'<(?:\w+:)?(?:procEvento|evento|retEvento)\w*[\s>]', txt[:400]):
        return _evento_chave(txt), None
    ch = m.group(1)
    if sub in ('NF-e Saídas', 'NFC-e Saídas'):
        return ch, _cnpj_bloco(txt, 'emit') == cnpj
    if sub == 'NF-e Entradas':
        return ch, _cnpj_bloco(txt, 'dest') == cnpj
    return ch, bool(re.search(rf'<(?:\w+:)?CNPJ>{cnpj}<', txt))


class _Filtro:
    def __init__(self, cnpj, sub):
        self.cnpj, self.sub = re.sub(r'\D', '', cnpj or ''), sub or ''
        self.minhas, self.outras = set(), set()

    def ativo(self):
        return len(self.cnpj) == 14

    def ver_xml(self, txt):
        ch, meu = _nota(txt, self.cnpj, self.sub)
        if meu is True:
            self.minhas.add(ch)
        elif meu is False:
            self.outras.add(ch)
        return ch, meu

    def aceita(self, rel, txt=None):
        """txt: conteúdo, para XML. PDF decide pela chave no nome."""
        if not self.ativo():
            return True
        if rel.lower().endswith('.xml') and txt is not None:
            ch, meu = _nota(txt, self.cnpj, self.sub)
            if meu is not None:
                return meu
            if not ch:
                return True
            if ch in self.minhas:
                return True
            if ch in self.outras:
                return False
            return self.sub in ('NF-e Saídas', 'NFC-e Saídas') and ch[6:20] == self.cnpj
        m = _RX_CH.search(os.path.basename(rel))
        if not m:
            return True
        ch = m.group(1)
        return ch not in self.outras and (ch in self.minhas or not self.outras)


def _ler(c):
    with open(c, encoding='utf-8', errors='replace') as fh:
        return fh.read()


def _filtro_pasta(origem, cnpj, sub):
    """Filtro alimentado pelos XMLs da pasta …/<tipo>/XML (a origem ou a vizinha da pasta PDF)."""
    f = _Filtro(cnpj, sub)
    if not f.ativo():
        return f
    px = origem if os.path.basename(origem).upper() == 'XML' else os.path.join(os.path.dirname(origem), 'XML')
    for _r, c in _arquivos(px).items() if os.path.isdir(px) else []:
        if c.lower().endswith('.xml'):
            try:
                f.ver_xml(_ler(c))
            except OSError:
                pass
    return f


def _filtro_zip(zip_path, cnpj, sub):
    f = _Filtro(cnpj, sub)
    if not f.ativo():
        return f
    zx = zip_path if zip_path.endswith(' - XML.zip') else zip_path[:-len(' - PDF.zip')] + ' - XML.zip' if zip_path.endswith(' - PDF.zip') else zip_path
    if os.path.exists(zx):
        try:
            with zipfile.ZipFile(zx) as z:
                for info in z.infolist():
                    if not info.is_dir() and info.filename.lower().endswith('.xml'):
                        f.ver_xml(z.read(info.filename).decode('utf-8', 'replace'))
        except zipfile.BadZipFile:
            pass
    return f


def publicar(origem, destino_zip, cnpj='', sub=''):
    flt = _filtro_pasta(origem, cnpj, sub)
    novos = {r: c for r, c in _arquivos(origem).items() if not _RX_COPIA.search(r)}
    if flt.ativo():
        novos = {r: c for r, c in novos.items() if flt.aceita(r, _ler(c) if r.lower().endswith('.xml') else None)}
    if not novos:
        return {'zip': destino_zip, 'qtd': 0, 'novos': 0, 'pulado': True}
    antigos = {}
    if os.path.exists(destino_zip):
        try:
            with zipfile.ZipFile(destino_zip) as z:
                antigos = {i.filename: i.file_size for i in z.infolist() if not i.is_dir()}
        except zipfile.BadZipFile:
            antigos = {}
    # nota cancelada depois: sai a versão normal
    tirar = set()
    for rel in novos:
        if rel.endswith('.CANCELADA.xml'):
            tirar.add(rel[:-len('.CANCELADA.xml')] + '.xml')
    tirar |= {rel for rel in antigos if _RX_COPIA.search(rel)}
    mover = {}
    if flt.ativo() and antigos:
        # zip de antes com documentos de outro estabelecimento da MESMA raiz (matriz × filial): vão para o zip dele
        # (mesmo nome com/sem " - FILIAL 0002"). Documento sem dono identificado fica onde está.
        with zipfile.ZipFile(destino_zip) as zv:
            pend = []
            for rel in antigos:
                if rel in novos:
                    continue
                if rel.lower().endswith('.xml'):
                    txt = zv.read(rel).decode('utf-8', 'replace')
                    ch, meu = _nota(txt, flt.cnpj, flt.sub)
                    if meu is False:
                        dono = _dono(txt, flt.sub)
                        if dono:
                            _DONOS[ch] = dono
                            if _mesma_raiz(dono, flt.cnpj):
                                mover.setdefault(dono, {})[rel] = zv.read(rel)
                        continue
                    if meu is None and ch:
                        pend.append((rel, ch))
                else:
                    m = _RX_CH.search(os.path.basename(rel))
                    if m:
                        pend.append((rel, m.group(1)))
            for rel, ch in pend:
                dono = _DONOS.get(ch) or (ch[6:20] if flt.sub in ('NF-e Saídas', 'NFC-e Saídas') else '')
                if dono and dono != flt.cnpj and _mesma_raiz(dono, flt.cnpj):
                    mover.setdefault(dono, {})[rel] = zv.read(rel)
        for d in mover.values():
            tirar |= set(d)
    entra = {rel: c for rel, c in novos.items() if rel not in antigos or antigos[rel] != os.path.getsize(c)}
    if not entra and not (tirar & set(antigos)):
        return {'zip': destino_zip, 'qtd': len(antigos), 'novos': 0}
    os.makedirs(os.path.dirname(destino_zip), exist_ok=True)
    tmp = destino_zip + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zn:
        if antigos:
            with zipfile.ZipFile(destino_zip) as zv:
                for info in zv.infolist():
                    if info.is_dir() or info.filename in entra or info.filename in tirar:
                        continue
                    zn.writestr(info, zv.read(info.filename))
        for rel, c in sorted(entra.items()):
            zn.write(c, rel)
    os.replace(tmp, destino_zip)
    movidos = 0
    for dono, arqs in mover.items():
        movidos += _juntar(_zip_de(destino_zip, dono), arqs)
    total = len((set(antigos) - tirar) | set(novos))
    return {'zip': destino_zip, 'qtd': total, 'novos': len([r for r in entra if r not in antigos]), 'movidos': movidos}


_DONOS = {}      # chave → CNPJ dono (das notas já vistas nesta execução: o zip de PDF vem depois do de XML)


def _dono(txt, sub):
    if sub in ('NF-e Saídas', 'NFC-e Saídas'):
        return _cnpj_bloco(txt, 'emit')
    if sub == 'NF-e Entradas':
        return _cnpj_bloco(txt, 'dest')
    return ''


def _mesma_raiz(a, b):
    return len(a or '') == 14 and len(b or '') == 14 and a[:8] == b[:8]


def _zip_de(destino_zip, cnpj):
    """Mesmo zip do mês para outro estabelecimento: "NFe Saidas 102026 - XML.zip" ↔ "NFe Saidas 102026 - FILIAL 0002 - XML.zip"."""
    d, n = os.path.split(destino_zip)
    m = re.match(r'^(.*?)(?: - FILIAL \d{4})?( - (?:XML|PDF)\.zip)$', n)
    if not m:
        return None
    suf = '' if cnpj[8:12] == '0001' else f' - FILIAL {cnpj[8:12]}'
    return os.path.join(d, f'{m.group(1)}{suf}{m.group(2)}')


def _juntar(destino_zip, arqs):
    """Acrescenta {rel: bytes} ao zip (o que já está lá com o mesmo nome fica)."""
    if not destino_zip or not arqs:
        return 0
    antigos = set()
    if os.path.exists(destino_zip):
        try:
            with zipfile.ZipFile(destino_zip) as z:
                antigos = {i.filename for i in z.infolist() if not i.is_dir()}
        except zipfile.BadZipFile:
            antigos = set()
    novos = {r: b for r, b in arqs.items() if r not in antigos}
    if not novos:
        return 0
    tmp = destino_zip + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zn:
        if antigos:
            with zipfile.ZipFile(destino_zip) as zv:
                for info in zv.infolist():
                    if not info.is_dir():
                        zn.writestr(info, zv.read(info.filename))
        for r, b in sorted(novos.items()):
            zn.writestr(r, b)
    os.replace(tmp, destino_zip)
    return len(novos)


def hidratar(zip_path, destino, cnpj='', sub=''):
    """Traz para a cópia de trabalho deste computador o que está no zip da pasta do cliente e ainda não está aqui
    (outro computador baixou): o painel e o relatório enxergam tudo o que já foi baixado. Com o CNPJ, só o que é dele."""
    if not os.path.exists(zip_path):
        return 0
    flt = _filtro_zip(zip_path, cnpj, sub)
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir() or '..' in info.filename.split('/') or info.filename.startswith('/'):
                continue
            if flt.ativo() and not flt.aceita(info.filename, z.read(info.filename).decode('utf-8', 'replace')
                                              if info.filename.lower().endswith('.xml') else None):
                continue
            alvo = os.path.join(destino, *info.filename.split('/'))
            if os.path.exists(alvo) and os.path.getsize(alvo) == info.file_size:
                continue
            if _RX_COPIA.search(info.filename):     # cópia antiga da mesma nota: não volta para este computador
                continue
            os.makedirs(os.path.dirname(alvo), exist_ok=True)
            with open(alvo, 'wb') as fh:
                fh.write(z.read(info.filename))
            n += 1
    return n


def processar(lista):
    feitos, erros = [], []
    for item in lista:
        try:
            if item.get('hidratar'):
                feitos.append({'hidratar': item['hidratar'], 'novos': hidratar(item['hidratar'], item['destino'], item.get('cnpj', ''), item.get('sub', ''))})
            elif item.get('copiar'):
                os.makedirs(os.path.dirname(item['para']), exist_ok=True)
                shutil.copyfile(item['copiar'], item['para'] + '.tmp')
                os.replace(item['para'] + '.tmp', item['para'])
                feitos.append({'arquivo': item['para']})
            else:
                feitos.append(publicar(item['origem'], item['zip'], item.get('cnpj', ''), item.get('sub', '')))
        except Exception as e:      # um zip com problema não para os outros
            erros.append(f"{os.path.basename(item.get('zip') or item.get('para') or '')}: {str(e)[:160]}")
    return {'ok': True, 'feitos': feitos, 'erros': erros}


def main_cli(argv):
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv and argv.index(n) + 1 < len(argv) else None
    try:
        with open(opt('--entrada'), encoding='utf-8') as fh:
            r = processar(json.load(fh))
    except Exception as e:
        r = {'erro': str(e)[:300]}
    with open(opt('--json'), 'w', encoding='utf-8') as fh:
        json.dump(r, fh, ensure_ascii=False)
    return 0
