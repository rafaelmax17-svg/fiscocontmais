# -*- coding: utf-8 -*-
"""Inutilizadas × Domínio — explica cada numeração faltante do relatório "Notas não lançadas" do Domínio.

Fontes, nesta ordem:
  1) Relatório do Domínio "Notas não lançadas de Saídas/Entradas" (PDF): faixas Inicial a Final, Série e Espécie.
  2) Portal Nacional da NF-e — "Consultar Inutilização" (CNPJ do emitente + ano): a lista que o portal devolve depois que a
     pessoa marca o "Sou humano" (o sistema NÃO resolve CAPTCHA) — Ano, Modelo, Série, Número Inicial, Número Final, Protocolo,
     Data/Hora e Recebimento AN. Chega aqui já lida pelo Electron, em JSON.
  3) SPED Fiscal do cliente (opcional, um ou mais meses): C100 de emissão própria (IND_EMIT = 0) — COD_SIT 05 numeração
     inutilizada, 02/03 cancelada, 04 denegada, demais = documento escriturado (Guia Prático da EFD ICMS/IPI, C100, campo
     COD_SIT; tabela 4.1.2).
  4) Saídas da SEFIN-RO (NF-e e NFC-e emitidas, baixadas nas Baixas DF-e pelo DFe-Download): a nota autorizada aparece com a
     chave de acesso ("Autorizada na SEFIN"). A consulta da SEFAZ por nota exige a chave (que tem um código aleatório do
     emitente), por isso o número só é conferido nas notas baixadas.
  0) Inutilizações feitas pelo próprio FiscoCont+ (protocolo guardado na hora do envio).

Inutilizar pelo sistema (Ajuste SINIEF 07/2005, cláusula décima quarta — pedido até o 10º dia do mês seguinte à quebra):
só o número sem registro em nenhuma fonte E cujo mês (pelas notas vizinhas da mesma série) tem as saídas da SEFIN baixadas.
Sem isso não há como garantir que o número não foi usado.

Cada número faltante recebe UMA situação, com o motivo; nada é "verificar".
"""
import json
import re
import sys
from collections import Counter, defaultdict

ESPECIE_MOD = (('NFC-E', '65'), ('CONSUMIDOR', '65'), ('NOTA FISCAL ELETR', '55'), ('NF-E', '55'), ('CONHECIMENTO', '57'),
               ('CT-E', '57'), ('NFCOM', '62'), ('NF3E', '66'), ('ENERGIA', '66'))
MOD_NOME = {'55': 'NF-e', '65': 'NFC-e', '57': 'CT-e', '62': 'NFCom', '66': 'NF3e'}
SIT = {
    'portal': ('Inutilizada no portal', '#1baf7a'),
    'cancelada': ('Cancelada no SPED do cliente', '#64748b'),
    'denegada': ('Denegada no SPED do cliente', '#94a3b8'),
    'sped_inut': ('Inutilizada só no SPED do cliente', '#eda100'),
    'escriturada': ('Escriturada no SPED, não lançada no Domínio', '#2f4090'),
    'sem_registro': ('Sem registro em nenhuma fonte', '#e34948'),
    'pendente': ('Não inutilizada no portal · falta o SPED do cliente', '#c084fc'),
    'sem_portal': ('Portal ainda não consultado', '#cbd5e1'),
    'sefin': ('Autorizada na SEFIN · não lançada no Domínio', '#3d55c4'),
    'sefin_canc': ('Autorizada e cancelada na SEFIN', '#7c8db5'),
}
ORDEM = list(SIT)


def _so(s):
    return re.sub(r'\D', '', str(s) if s is not None else '')


def _int(s):
    s = _so(s)
    return int(s) if s else 0


def _modelo(especie):
    e = (especie or '').upper()
    for chave, mod in ESPECIE_MOD:
        if chave in e:
            return mod
    return ''


def ler_dominio(caminho):
    """Lê o PDF "Notas não lançadas" do Domínio."""
    import pdfplumber
    out = {'empresa': '', 'cnpj': '', 'ie': '', 'tipo': '', 'faixas': []}
    rx = re.compile(r'^\s*(\d+)\s+(\d+)\s+(\d+)\s+(.+?)\s*$')
    with pdfplumber.open(caminho) as pdf:
        for pg in pdf.pages:
            for ln in (pg.extract_text() or '').splitlines():
                if ln.startswith('Empresa:') and not out['empresa']:
                    out['empresa'] = re.sub(r'\s+Emiss[ãa]o:.*$', '', ln[8:]).strip()
                elif ln.startswith('CNPJ:') and not out['cnpj']:
                    out['cnpj'] = _so(ln.split('Página')[0])[:14]
                elif ln.startswith('Insc. Est.:') and not out['ie']:
                    out['ie'] = _so(ln)
                elif 'Notas não lançadas' in ln and not out['tipo']:
                    out['tipo'] = 'Entradas' if 'Entrada' in ln else 'Saídas'
                else:
                    m = rx.match(ln)
                    if m and not ln.startswith('Inicial'):
                        ini, fim, serie, esp = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
                        if fim >= ini and fim - ini < 100000:
                            out['faixas'].append({'ini': ini, 'fim': fim, 'serie': serie, 'especie': esp, 'modelo': _modelo(esp)})
    if not out['faixas']:
        raise ValueError('Não encontrei as faixas de numeração no PDF. Use o relatório "Notas não lançadas" do Domínio.')
    return out


def ler_sped(caminhos):
    """{(modelo, série, número): {...}} das notas de emissão própria (C100 IND_EMIT = 0)."""
    import fiscal_core as fc
    idx, info = {}, []
    for c in caminhos or []:
        texto, _ = fc._ler_sped(c)
        per = cnpj = nome = ''
        for ln in texto.splitlines():
            if not ln.startswith('|'):
                continue
            f = ln.split('|')
            if f[1] == '0000':
                per = f'{f[4][2:4]}/{f[4][4:]}' if len(f) > 4 and len(f[4]) == 8 else ''
                nome, cnpj = (f[6] if len(f) > 6 else ''), (f[7] if len(f) > 7 else '')
            elif f[1] == 'C100' and len(f) > 9 and f[3] == '0':
                k = (f[5], _int(f[7]), _int(f[8]))
                idx[k] = {'sit': f[6], 'chave': f[9] if len(f) > 9 else '', 'data': f[10] if len(f) > 10 else '',
                          'valor': f[12] if len(f) > 12 else '', 'periodo': per}
        info.append({'arquivo': c.replace('\\', '/').split('/')[-1], 'periodo': per, 'cnpj': cnpj, 'empresa': nome})
    return idx, info


RX_ID = re.compile(r'Id="NFe(\d{44})"')


def _tag(t, tag):
    m = re.search(rf'<(?:\w+:)?{tag}\b[^>]*>([^<]*)</', t)
    return m.group(1).strip() if m else ''


def ler_saidas(cfg, cnpj):
    """cfg: [{'mod': '55'|'65', 'comp': 'AAAA-MM', 'completo': bool, 'caminhos': [pastas ou .zip]}] — saídas da SEFIN-RO.
    -> ({(modelo, série, número): {'chave', 'data' 'AAAA-MM-DD', 'cancelada'}}, {(modelo, 'AAAA-MM')} cobertos, lidos)."""
    from fiscal_core import coletar_xmls, _read_text
    cnpj = _so(cnpj)
    cob = {(str(c.get('mod')), c.get('comp')) for c in cfg or [] if c.get('completo') and c.get('comp')}
    caminhos = sorted({p for c in cfg or [] for p in (c.get('caminhos') or [])})
    idx, canc, lidos = {}, set(), 0
    for arq in coletar_xmls(caminhos) if caminhos else []:
        try:
            t = _read_text(arq)
        except Exception:
            continue
        lidos += 1
        m = RX_ID.search(t)
        if m:
            ch = m.group(1)
            if ch[6:20] != cnpj:
                continue
            mod, ser, num = ch[20:22], int(ch[22:25]), int(ch[25:34])
            dh = _tag(t, 'dhEmi') or _tag(t, 'dEmi')
            idx[(mod, ser, num)] = {'chave': ch, 'data': dh[:10]}
        elif _tag(t, 'tpEvento') == '110111':
            canc.add(_tag(t, 'chNFe'))
    for v in idx.values():
        v['cancelada'] = v['chave'] in canc
    # zip da pasta do cliente (pode ser de outra empresa com o mesmo nome — matriz × filial): o mês só conta se houver nota
    # emitida por este CNPJ nele
    tem = {(m_, (v.get('data') or '')[:7]) for (m_, _s, _n), v in idx.items()}
    for c in cfg or []:
        k = (str(c.get('mod')), c.get('comp'))
        if c.get('exigeNotas') and k in cob and k not in tem \
                and not any(x.get('completo') and not x.get('exigeNotas') and (str(x.get('mod')), x.get('comp')) == k for x in cfg):
            cob.discard(k)
    return idx, cob, lidos


def _comp_sped(d):
    return f'{d[4:8]}-{d[2:4]}' if len(d or '') == 8 else ''


def _meses(a, b):
    out, (y, m) = [], (int(a[:4]), int(a[5:7]))
    while f'{y:04d}-{m:02d}' <= b and len(out) < 24:
        out.append(f'{y:04d}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _prazo(comp):
    """Último dia para pedir a inutilização: dia 10 do mês seguinte (Ajuste SINIEF 07/2005, cláusula décima quarta)."""
    import datetime
    y, m = int(comp[:4]), int(comp[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    lim = datetime.date(y, m, 10)
    return lim.strftime('%d/%m/%Y'), datetime.date.today() <= lim


def _br_iso(d):
    return f'{d[8:10]}/{d[5:7]}/{d[:4]}' if len(d or '') >= 10 else (d or '')


def _mes_br(c):
    return f'{c[5:7]}/{c[:4]}' if len(c or '') == 7 else c


def _br_data(d):
    return f'{d[:2]}/{d[2:4]}/{d[4:]}' if len(d or '') == 8 else (d or '')


def conferir(dominio, portal=None, sped_idx=None, sped_info=None, saidas=None, feitas=None):
    # portal: lista de linhas, ou {'consultado': True, 'anos': ['2026'], 'linhas': [...]} (consulta feita, mesmo sem nenhuma inutilização)
    # 'fontes': portais consultados — 'nfe' (Portal Nacional da NF-e) e 'nfce-ro' (portal da NFC-e da SEFIN-RO)
    anos_cons, fontes = [], None
    if isinstance(portal, dict):
        consultado = bool(portal.get('consultado'))
        anos_cons = [str(a) for a in portal.get('anos') or []]
        if portal.get('fontes') is not None:
            fontes = set(portal.get('fontes') or [])
        portal = portal.get('linhas') or []
    else:
        portal = portal or []
        consultado = bool(portal)

    def _consultado(mod):
        if fontes is None:
            return consultado
        return ('nfce-ro' in fontes) if mod == '65' else ('nfe' in fontes)

    def _onde(mod):
        return 'no portal da NFC-e (SEFIN-RO)' if mod == '65' else 'no portal da NF-e'
    pf = defaultdict(list)
    for r in portal:
        pf[(str(r.get('modelo') or '').strip(), _int(r.get('serie')))].append(r)
    nums = []
    for fx in dominio['faixas']:
        for n in range(fx['ini'], fx['fim'] + 1):
            nums.append((fx['modelo'], fx['serie'], n, fx['especie']))
    s_idx, s_cob, s_lidos = saidas if saidas else ({}, set(), 0)
    # datas conhecidas de cada série (saídas da SEFIN e SPED): o mês de um número faltante sai das notas vizinhas
    datas = defaultdict(dict)
    for (m_, s_, n_), v in s_idx.items():
        if v.get('data'):
            datas[(m_, s_)][n_] = v['data'][:7]
    for (m_, s_, n_), v in (sped_idx or {}).items():
        c = _comp_sped(v.get('data'))
        if c:
            datas[(m_, s_)].setdefault(n_, c)
    ordenados = {k: sorted(v) for k, v in datas.items()}

    def _mes_de(mod, ser, n):
        import bisect
        lst = ordenados.get((mod, ser)) or []
        i = bisect.bisect_left(lst, n)
        if i == 0 or i >= len(lst):
            return []
        a, b = datas[(mod, ser)][lst[i - 1]], datas[(mod, ser)][lst[i]]
        return _meses(min(a, b), max(a, b))
    fx_feitas = defaultdict(list)
    for r in feitas or []:
        fx_feitas[(str(r.get('modelo')), _int(r.get('serie')))].append(r)
    res = []
    for mod, ser, n, esp in nums:
        sit, prot, data, obs = '', '', '', ''
        inut, mes, prazo = False, '', ''
        for r in fx_feitas.get((mod, ser), []):
            if _int(r.get('ini')) <= n <= _int(r.get('fim')):
                sit, prot, data = 'portal', r.get('protocolo', ''), r.get('data', '')
                obs = 'inutilizada pelo FiscoCont+' + (f" ({r['quem']})" if r.get('quem') else '')
                break
        for r in ([] if sit else pf.get((mod, ser), [])):
            if _int(r.get('ini')) <= n <= _int(r.get('fim')):
                sit, prot, data = 'portal', r.get('protocolo', ''), r.get('data', '')
                obs = f"recebido no Ambiente Nacional em {r['receb']}" if r.get('receb') else ''
                break
        if not sit and (mod, ser, n) in s_idx:
            d = s_idx[(mod, ser, n)]
            prot = d['chave']
            if d['cancelada']:
                sit, obs = 'sefin_canc', f"nota emitida em {_br_iso(d['data'])} e cancelada (saídas baixadas da SEFIN): não é numeração faltante"
            else:
                sit, obs = 'sefin', f"nota autorizada em {_br_iso(d['data'])} (saídas baixadas da SEFIN): falta lançar no Domínio"
        if not sit and sped_idx is not None:
            d = sped_idx.get((mod, ser, n))
            if d:
                cs = d['sit']
                if cs == '05':
                    sit, obs = 'sped_inut', f"situação 05 (numeração inutilizada) no SPED {d['periodo']}, mas não consta na consulta " + _onde(mod).replace('no ', 'do ', 1) + ' — pedir ao cliente o protocolo da inutilização'
                elif cs in ('02', '03'):
                    sit, obs = 'cancelada', f"situação {cs} no SPED {d['periodo']}: nota autorizada e cancelada — não é numeração faltante"
                elif cs == '04':
                    sit, obs = 'denegada', f"situação 04 no SPED {d['periodo']}: uso denegado — não é numeração faltante"
                else:
                    sit = 'escriturada'
                    obs = f"está no SPED do cliente ({d['periodo']}" + (f", emitida em {_br_data(d['data'])}" if d['data'] else '') + (
                        f", R$ {d['valor']}" if d['valor'] else '') + '): falta lançar no Domínio'
                    prot = d['chave']
        if not sit:
            if not _consultado(mod):
                sit, obs = 'sem_portal', ('consulte o portal da NFC-e de Rondônia (CNPJ e ano)' if mod == '65' else 'consulte o portal da NF-e (CNPJ e ano)')
            elif sped_idx is None:
                sit, obs = 'pendente', f'não está inutilizada {_onde(mod)}: importe o SPED Fiscal do cliente para conferir'
            else:
                sit, obs = 'sem_registro', f'não está inutilizada {_onde(mod)} nem no SPED do cliente: pedir ao cliente o XML da nota ou da inutilização'
        if sit in ('sem_registro', 'pendente') and _consultado(mod) and mod in ('55', '65'):
            ms = _mes_de(mod, ser, n)
            if ms and all((mod, c) in s_cob for c in ms):
                sit, inut, mes = 'sem_registro', True, ms[-1]
                lim, ok = _prazo(mes)
                prazo = 'dentro' if ok else 'fora'
                obs = (f"não está inutilizada {_onde(mod)}, nem nas saídas da SEFIN de {', '.join(_mes_br(c) for c in ms)}"
                       + (', nem no SPED do cliente' if sped_idx is not None else '')
                       + f": pode ser inutilizada (prazo até {lim}{'' if ok else ' — fora do prazo'})")
            elif ms:
                falta = [c for c in ms if (mod, c) not in s_cob]
                obs += f" · para inutilizar pelo sistema, baixe as saídas de {', '.join(_mes_br(c) for c in falta)} nas Baixas DF-e"
            else:
                obs += ' · o mês do número não foi identificado (sem notas vizinhas da série nas saídas da SEFIN nem no SPED): não dá para inutilizar pelo sistema'
        res.append({'modelo': mod, 'serie': ser, 'num': n, 'especie': esp, 'sit': sit, 'prot': prot, 'data': data, 'obs': obs,
                    'inut': inut, 'mes': mes, 'prazo': prazo})
    # junta de volta em faixas (números seguidos com a mesma situação e o mesmo protocolo)
    faixas = []
    for r in res:
        u = faixas[-1] if faixas else None
        if u and u['modelo'] == r['modelo'] and u['serie'] == r['serie'] and u['fim'] + 1 == r['num'] and u['sit'] == r['sit'] \
                and u['prot'] == r['prot'] and u['obs'] == r['obs'] and r['sit'] not in ('escriturada', 'sefin', 'sefin_canc') \
                and u['inut'] == r['inut'] and u['mes'] == r['mes']:
            u['fim'] = r['num']
            u['qtd'] += 1
        else:
            faixas.append({'modelo': r['modelo'], 'serie': r['serie'], 'ini': r['num'], 'fim': r['num'], 'qtd': 1, 'sit': r['sit'],
                           'prot': r['prot'], 'data': r['data'], 'obs': r['obs'], 'especie': r['especie'],
                           'inut': r['inut'], 'mes': r['mes'], 'prazo': r['prazo']})
    cont = Counter(r['sit'] for r in res)
    por_serie = defaultdict(Counter)
    for r in res:
        por_serie[(r['modelo'], r['serie'])][r['sit']] += 1
    anos = sorted(set(anos_cons) | {('20' + str(r['ano'])) if len(str(r.get('ano', ''))) == 2 else str(r['ano']) for r in portal if r.get('ano')})
    return {'empresa': dominio.get('empresa', ''), 'cnpj': dominio.get('cnpj', ''), 'ie': dominio.get('ie', ''),
            'tipo': dominio.get('tipo', ''), 'faixas_dominio': len(dominio['faixas']), 'numeros': len(res),
            'situacao': {k: cont.get(k, 0) for k in ORDEM if cont.get(k)},
            'por_serie': [{'modelo': m, 'serie': s, 'nome': f"{MOD_NOME.get(m, m or '?')} · série {s}", 'total': sum(c.values()),
                           'sit': dict(c)} for (m, s), c in sorted(por_serie.items(), key=lambda x: (x[0][0] != '55', x[0][0], x[0][1]))],
            'portal': {'consultado': consultado, 'fontes': sorted(fontes) if fontes is not None else (['nfe'] if consultado else []), 'qtd': len(portal), 'anos': anos,
                       'modelos': sorted({str(r.get('modelo', '')) for r in portal})},
            'sped': sped_info or [], 'faixas': faixas,
            'saidas': {'lidos': s_lidos, 'notas': len(s_idx), 'meses': sorted({f'{m_}|{c}' for m_, c in s_cob})},
            'inutilizaveis': [{k: f[k] for k in ('modelo', 'serie', 'ini', 'fim', 'mes', 'prazo')} for f in faixas if f['inut']]}


def _fmt_num(f):
    return f"{f['ini']}" if f['ini'] == f['fim'] else f"{f['ini']} a {f['fim']}"


HTML = r'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Inutilizadas × Domínio</title><style>
*{box-sizing:border-box}body{margin:0;font-family:"Segoe UI",Inter,Arial,sans-serif;background:#f4f6fb;color:#141b2d;padding:18px 22px;font-size:13px}
.kp{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:14px}.kp div{background:#fff;border-radius:12px;padding:11px 13px;border-top:4px solid #c9cfdc;box-shadow:0 4px 14px rgba(20,27,45,.06);animation:sobe .45s both}
.kp span{display:block;font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;color:#5a6785}.kp b{display:block;font-size:24px;margin-top:2px}.kp small{font-size:11px;color:#5a6785}
.g2{display:grid;grid-template-columns:1fr 1.4fr;gap:14px;margin-bottom:14px}.c{background:#fff;border:1px solid #e8ebf3;border-radius:12px;padding:14px 16px;animation:sobe .5s both}.c h4{margin:0 0 10px;font-size:13.5px}
.dn{display:flex;align-items:center;gap:22px}.lgs{flex:1;display:flex;flex-direction:column;gap:12px}
.lg{display:grid;grid-template-columns:12px 1fr auto;gap:4px 9px;align-items:center;font-size:12.5px;cursor:pointer;border-radius:10px;padding:5px 7px;transition:background .2s,opacity .2s}
.lg:hover{background:#f4f6fb}.lg i{width:12px;height:12px;border-radius:4px}.lg b{font-size:15px;font-variant-numeric:tabular-nums}
.lg .br{grid-column:2/4;height:7px;background:#eef0f6;border-radius:8px;overflow:hidden}.lg .br em{display:block;height:100%;width:0;border-radius:8px}
.lg.apaga,.arco.apaga{opacity:.28}.arco{cursor:pointer;transition:opacity .25s}
#dn text{font-family:"Segoe UI",Inter,Arial,sans-serif}
.srg{display:grid;grid-template-columns:minmax(120px,auto) 1fr 66px;gap:16px 14px;align-items:center}.srl{display:flex;flex-direction:column;gap:3px;font-size:13px;font-weight:700}.srl small{font-weight:500;color:#5a6785;font-size:11.5px}.md{display:inline-block;font-size:10.5px;font-weight:800;letter-spacing:.03em;border-radius:6px;padding:2px 6px;color:#fff;margin-right:5px;background:#64748b}.sb{display:flex;gap:4px;height:34px}.sb i{display:flex;align-items:center;justify-content:flex-end;padding-right:9px;color:#fff;font-style:normal;font-weight:800;font-size:12.5px;border-radius:9px;overflow:hidden;white-space:nowrap;height:100%;width:0;min-width:0;cursor:pointer;transition:opacity .2s;font-variant-numeric:tabular-nums}.sb i.apaga{opacity:.28}.spc{text-align:right;font-size:18px;font-weight:800;font-variant-numeric:tabular-nums}.spc small{display:block;font-size:10.5px;color:#5a6785;font-weight:600}.slg{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:11.5px;color:#475569;margin-top:14px}.slg span{display:flex;align-items:center;gap:5px}.slg i{width:9px;height:9px;border-radius:3px}
.tw{background:#fff;border:1px solid #e8ebf3;border-radius:12px;overflow:hidden;animation:sobe .55s both}.tb{display:flex;gap:7px;align-items:center;padding:10px 12px;border-bottom:1px solid #eef0f6;flex-wrap:wrap}
.f{border:1px solid #d8dcea;border-radius:999px;padding:5px 11px;font-size:11.5px;font-weight:600;color:#475569;cursor:pointer;user-select:none}.f.on{background:#1f2a5a;color:#fff;border-color:#1f2a5a}
.q{margin-left:auto;border:1px solid #d8dcea;border-radius:9px;padding:7px 10px;width:240px;font-size:12px;outline:0}
table{width:100%;border-collapse:collapse;font-size:12.3px}th{background:#f6f7fb;text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.04em;color:#5a6785;padding:8px 10px;border-bottom:1px solid #e8ebf3;position:sticky;top:0}
td{padding:8px 10px;border-bottom:1px solid #f0f2f7;vertical-align:top}.mono{font-family:Consolas,monospace;font-weight:700;white-space:nowrap}.pl{display:inline-block;font-size:11px;font-weight:800;border-radius:999px;padding:3px 9px;white-space:nowrap;color:#fff}
.ob{color:#475569;max-width:430px}.bi{border:0;border-radius:8px;padding:6px 11px;font-size:11.5px;font-weight:700;cursor:pointer;white-space:nowrap;background:#b42318;color:#fff}.bi.l{background:#eef2ff;color:#1f2a5a}.bi:disabled{opacity:.45;cursor:default}.mais{padding:10px;text-align:center;color:#5a6785;font-size:12px}
.src{font-size:11.5px;color:#5a6785;margin:-4px 0 12px;line-height:1.5}
@keyframes sobe{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.kp div,.c,.tw{animation:none}}
</style></head><body>
<div class="src" id="src"></div>
<div class="kp" id="kp"></div>
<div class="g2"><div class="c"><h4>Situação dos números faltantes</h4><div class="dn"><svg width="220" height="220" viewBox="0 0 220 220" id="dn"></svg><div class="lgs" id="lgs"></div></div></div>
<div class="c"><h4>Por modelo e série</h4><div id="series"></div></div></div>
<div class="tw"><div class="tb" id="fil"></div><table><thead><tr><th>Modelo</th><th style="text-align:center">Série</th><th>Número</th><th>Situação</th><th>Protocolo / chave</th><th>Data da inutilização</th><th>Observação</th><th>Ação</th></tr></thead><tbody id="tb"></tbody></table></div>
<script>
const D=/*DADOS*/;const S=/*SIT*/;const MN={'55':'NF-e','65':'NFC-e','57':'CT-e','62':'NFCom','66':'NF3e'};
const $=s=>document.querySelector(s);const e=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const n=v=>(v||0).toLocaleString('pt-BR');const sit=D.situacao;
const g=k=>sit[k]||0;
$('#src').innerHTML=`<b>${e(D.empresa)}</b> · CNPJ ${e(D.cnpj)} · relatório do Domínio: ${n(D.faixas_dominio)} faixa(s), ${n(D.numeros)} número(s) · portais: ${D.portal.consultado?`${e((D.portal.fontes||[]).map(f=>f==='nfce-ro'?'NFC-e RO':'NF-e').join(' e '))} · ${n(D.portal.qtd)} inutilização(ões) no ano ${e(D.portal.anos.join(', '))}`:'não consultados'} · SPED do cliente: ${D.sped.length?D.sped.map(s=>`${e(s.periodo)}${s.cnpj&&D.cnpj&&s.cnpj!==D.cnpj?' <b style="color:#b4234a">(outro CNPJ)</b>':''}`).join(', '):'não importado'}`;
const K=[['Números faltantes no Domínio',D.numeros,`${n(D.faixas_dominio)} faixa(s)`,'#c9cfdc'],['Inutilizados no portal',g('portal'),'com protocolo e data','#1baf7a'],
['Explicados pelo SPED / SEFIN',g('cancelada')+g('denegada')+g('sped_inut')+g('sefin_canc'),'cancelada · denegada · inutilizada','#64748b'],['Faltam lançar no Domínio',g('escriturada')+g('sefin'),'estão no SPED ou nas saídas da SEFIN','#2f4090'],
['Sem explicação ainda',g('sem_registro')+g('pendente')+g('sem_portal'),g('sem_registro')?'pedir ao cliente':(g('pendente')?'importe o SPED do cliente':'consulte o portal'),'#e34948']];
$('#kp').innerHTML=K.map(([t,v,s,c],i)=>`<div style="border-top-color:${c};animation-delay:${i*.06}s"><span>${t}</span><b>${n(v)}</b><small>${s}</small></div>`).join('');
// Anel segmentado (modelo A): pontas arredondadas, espaço entre as fatias, brilho e desenho animado com o número subindo
const tot=D.numeros||1,R=84,SW=22,TAU=Math.PI*2,CX=110;
const claro=(h,f)=>{const x=parseInt(h.slice(1),16),r=x>>16,g2=x>>8&255,b=x&255,m=v=>Math.round(v+(255-v)*f);return`rgb(${m(r)},${m(g2)},${m(b)})`};
const ents=Object.entries(sit).filter(([k,v])=>v>0);
const semExp=g('sem_registro')+g('pendente')+g('sem_portal'),expl=Math.round(100*(tot-semExp)/tot);
let defs='<defs><filter id="gl" filterUnits="userSpaceOnUse" x="0" y="0" width="220" height="220"><feGaussianBlur stdDeviation="5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>';
ents.forEach(([k],i)=>{defs+=`<linearGradient id="gr${i}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${claro(S[k][1],.32)}"/><stop offset="1" stop-color="${S[k][1]}"/></linearGradient>`;});
defs+='</defs>';
$('#dn').innerHTML=defs+`<circle cx="${CX}" cy="${CX}" r="${R}" fill="none" stroke="#eef0f6" stroke-width="${SW}"/>`
 +ents.map(([k],i)=>`<path class="arco" data-k="${k}" fill="none" stroke="url(#gr${i})" stroke-width="${SW}" stroke-linecap="round" filter="url(#gl)"/>`).join('')
 +`<text x="${CX}" y="${CX+4}" text-anchor="middle" font-size="44" font-weight="800" fill="#141b2d" id="dnN">0</text>`
 +`<text x="${CX}" y="${CX+26}" text-anchor="middle" font-size="12" fill="#5a6785">números faltantes</text>`
 +`<text x="${CX}" y="${CX+45}" text-anchor="middle" font-size="12" font-weight="700" fill="${expl===100?'#109868':'#b45309'}" id="dnP" opacity="0">${expl}% explicados</text>`;
$('#lgs').innerHTML=ents.map(([k,v])=>`<div class="lg" data-k="${k}"><i style="background:${S[k][1]}"></i><span>${S[k][0]}</span><b data-v="${v}">0</b><div class="br"><em data-w="${100*v/tot}" style="background:linear-gradient(90deg,${claro(S[k][1],.32)},${S[k][1]})"></em></div></div>`).join('');
const arcoD=(a0,a1)=>{if(a1-a0<0.0005)a1=a0+0.0005;const p=a=>[CX+R*Math.cos(a-Math.PI/2),CX+R*Math.sin(a-Math.PI/2)];const[x0,y0]=p(a0),[x1,y1]=p(a1);return`M${x0.toFixed(2)} ${y0.toFixed(2)}A${R} ${R} 0 ${a1-a0>Math.PI?1:0} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`};
const GAP=ents.length>1?(SW/R)+0.06:0;let ac=0;
// fatia pequena (ex.: 1 de 286) ganha um tamanho mínimo para não sumir nem encostar na vizinha; a diferença sai da maior
const MIN=GAP+0.07,ang=ents.map(([k,v])=>v/tot*TAU);
if(ents.length>1){let falta=0;ang.forEach((a,i)=>{if(a<MIN){falta+=MIN-a;ang[i]=MIN;}});const im=ang.indexOf(Math.max(...ang));ang[im]-=falta;}
const fat=ents.map(([k],i)=>{const a0=ac,a1=ac+ang[i];ac=a1;return{k,a0,a1}});
const pathEls=[...document.querySelectorAll('#dn .arco')],bs=[...document.querySelectorAll('.lg b')],ems=[...document.querySelectorAll('.lg em')];
const eo=x=>1-Math.pow(1-Math.max(0,Math.min(1,x)),3);
function quadro(t){
 const pr=eo(t/1.6)*TAU;
 fat.forEach((f,i)=>{const ini=f.a0+GAP/2,fimF=Math.max(ini,f.a1-GAP/2);const el=pathEls[i];
  if(ents.length===1&&pr>=TAU-1e-6){el.setAttribute('d',`M${CX} ${CX-R}A${R} ${R} 0 1 1 ${CX-0.01} ${CX-R}`);return;}
  if(pr<=ini){el.setAttribute('d','');return;} el.setAttribute('d',arcoD(ini,Math.min(fimF,pr)));});
 const k=eo(t/1.9);$('#dnN').textContent=n(Math.round(tot*k));
 $('#dnP').setAttribute('opacity',Math.max(0,Math.min(1,(t-1.7)/0.4)));
 bs.forEach((b,i)=>{const kk=eo((t-0.15-i*0.12)/1.3);b.textContent=n(Math.round(+b.dataset.v*kk));ems[i].style.width=(+ems[i].dataset.w*kk)+'%';});
}
const reduz=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
if(reduz){quadro(9);}else{const t0=performance.now();const passo=now=>{const t=(now-t0)/1000;quadro(t);if(t<2.4)requestAnimationFrame(passo);else quadro(9);};requestAnimationFrame(passo);}
// Por modelo e série (modelo B): barra segmentada com o número dentro e o % já explicado
const SEMX=['sem_registro','pendente','sem_portal'],MC={'55':'#2f4090','65':'#7c3aed','57':'#0e7490'};
$('#series').innerHTML='<div class="srg">'+D.por_serie.map((s,i)=>{const ks=Object.keys(S).filter(k=>s.sit[k]);const m=ks.length;
 const ex=Math.round(100*(s.total-SEMX.reduce((a,k)=>a+(s.sit[k]||0),0))/s.total);
 return `<div class="srl"><span><span class="md" style="background:${MC[s.modelo]||'#64748b'}">${e(MN[s.modelo]||s.modelo||'?')}</span>série ${e(s.serie)}</span><small>${n(s.total)} número(s)</small></div>`
 +`<div class="sb">${ks.map(k=>{const p=100*s.sit[k]/s.total;return`<i data-k="${k}" data-v="${s.sit[k]}" data-w="calc(${p}% - ${(4*(m-1)*p/100).toFixed(2)}px)" data-p="${p}" style="background:linear-gradient(90deg,${claro(S[k][1],.32)},${S[k][1]})" title="${e(S[k][0])}: ${n(s.sit[k])}"></i>`}).join('')}</div>`
 +`<div class="spc" style="color:${ex===100?'#109868':'#b45309'}" data-ex="${ex}">0%<small>explicado</small></div>`}).join('')+'</div>'
 +'<div class="slg">'+Object.keys(S).filter(k=>sit[k]).map(k=>`<span><i style="background:${S[k][1]}"></i>${e(S[k][0])}</span>`).join('')+'</div>';
const segs=[...document.querySelectorAll('.sb i')],pcs=[...document.querySelectorAll('.spc')];
segs.forEach(x=>{x.style.width=x.dataset.w;x.dataset.px=x.getBoundingClientRect().width;x.style.width='0';x.style.minWidth='0';});
function quadroS(t){
 document.querySelectorAll('.sb').forEach((b,i)=>{const k=eo((t-0.25-i*0.15)/1.3);
  b.querySelectorAll('i').forEach(x=>{x.style.width=`calc((${x.dataset.w}) * ${k.toFixed(4)})`;x.style.minWidth=k>0.05?'6px':'0';x.textContent=(+x.dataset.px>=34&&k>0.45)?n(Math.round(+x.dataset.v*k)):'';});
  const pc=pcs[i];pc.firstChild.textContent=Math.round(+pc.dataset.ex*k)+'%';});
}
if(reduz){quadroS(9);}else{const t1=performance.now();const passoS=now=>{const t=(now-t1)/1000;quadroS(t);if(t<2.4)requestAnimationFrame(passoS);else quadroS(9);};requestAnimationFrame(passoS);}
let filtro='',busca='';let PODE=false;
function acao(f){const i=D.faixas.indexOf(f);
 if(f.inut)return PODE?`<button class="bi" data-inut="${i}">Inutilizar</button>`:'<small style="color:#8a93a8">inutilizar: só com liberação do Admin</small>';
 if((f.sit==='sefin'||f.sit==='escriturada')&&/^\d{44}$/.test(f.prot))return`<button class="bi l" data-copia="${f.prot}">Copiar chave</button>`;return'—';}
window.addEventListener('message',ev=>{const d=ev.data||{};if(d.fc==='pode'){PODE=!!d.v;desenha();}
 if(d.fc==='inutilizado'){D.faixas.forEach(f=>{if(f.modelo===d.modelo&&+f.serie===+d.serie&&f.ini>=d.ini&&f.fim<=d.fim&&f.inut){f.sit='portal';f.inut=false;f.prot=d.prot;f.data=d.data;f.obs='inutilizada agora pelo FiscoCont+';}});desenha();}});
const FIL=[['','Todos'],...Object.keys(S).filter(k=>sit[k]).map(k=>[k,S[k][0]])];
$('#fil').innerHTML=FIL.map(([k,t])=>`<span class="f${k===''?' on':''}" data-k="${k}">${e(t)} (${k?n(D.faixas.filter(f=>f.sit===k).length):n(D.faixas.length)})</span>`).join('')+'<input class="q" id="q" placeholder="Buscar número, série ou protocolo">';
function desenha(){let L=D.faixas.filter(f=>(!filtro||f.sit===filtro)&&(!busca||`${f.ini} ${f.fim} ${f.serie} ${f.prot} ${f.obs}`.toLowerCase().includes(busca)||(f.ini<=+busca&&+busca<=f.fim)));
 $('#tb').innerHTML=L.slice(0,1500).map(f=>`<tr><td>${MN[f.modelo]||e(f.especie)}</td><td style="text-align:center">${f.serie}</td><td class="mono">${f.ini===f.fim?f.ini:f.ini+' a '+f.fim}${f.qtd>1?` <span style="color:#8a93a8;font-weight:400">(${f.qtd})</span>`:''}</td>
 <td><span class="pl" style="background:${S[f.sit][1]}">${e(S[f.sit][0])}</span></td><td class="mono" style="font-size:11.5px">${e(f.prot)||'—'}</td><td>${e(f.data)||'—'}</td><td class="ob">${e(f.obs)||'—'}</td><td>${acao(f)}</td></tr>`).join('')
 +(L.length>1500?`<tr><td colspan="8" class="mais">Mostrando 1.500 de ${n(L.length)} — a lista completa está no Excel.</td></tr>`:'')+(L.length?'':'<tr><td colspan="8" class="mais">Nada com esse filtro.</td></tr>');
 document.querySelectorAll('[data-inut]').forEach(b=>b.onclick=()=>{const f=D.faixas[+b.dataset.inut];parent.postMessage({fc:'inutilizar',f:{modelo:f.modelo,serie:f.serie,ini:f.ini,fim:f.fim,mes:f.mes,prazo:f.prazo}},'*');});
 document.querySelectorAll('[data-copia]').forEach(b=>b.onclick=()=>{parent.postMessage({fc:'copiar',texto:b.dataset.copia},'*');b.textContent='Copiada';setTimeout(()=>{b.textContent='Copiar chave'},1500);});
 document.querySelectorAll('.f').forEach(x=>x.classList.toggle('on',x.dataset.k===filtro));
 document.querySelectorAll('.lg,.arco,.sb i').forEach(x=>x.classList.toggle('apaga',!!filtro&&x.dataset.k!==filtro));}
document.querySelectorAll('.f').forEach(x=>x.onclick=()=>{filtro=x.dataset.k;desenha();});
document.querySelectorAll('.lg,.arco,.sb i').forEach(x=>x.addEventListener('click',()=>{filtro=filtro===x.dataset.k?'':x.dataset.k;desenha();}));
$('#q').oninput=ev=>{busca=ev.target.value.trim().toLowerCase();desenha();};desenha();
</script></body></html>'''


def gerar_html(res, caminho, exportar=False, logo=''):
    """exportar=True: arquivo para guardar/enviar — mesmo painel animado, com cabeçalho, sem a coluna Ação
    (os botões Inutilizar/Copiar só funcionam dentro do FiscoCont+)."""
    h = HTML.replace('/*DADOS*/', json.dumps(res, ensure_ascii=False).replace('</', '<\\/')).replace('/*SIT*/', json.dumps(SIT, ensure_ascii=False))
    if exportar:
        from datetime import datetime
        lg = f'<img src="{logo}" alt="" style="height:44px;background:#fff;border-radius:10px;padding:4px 7px">' if logo else ''
        cab = ('<div class="cab">' + lg + '<div><small>INUTILIZADAS × DOMÍNIO</small><h1>Conferência da numeração faltante</h1>'
               f'<p>Gerado pelo FiscoCont+ em {datetime.now().strftime("%d/%m/%Y às %H:%M")}</p></div></div>')
        css = ('<style>.cab{display:flex;gap:16px;align-items:center;background:linear-gradient(120deg,#1b2350,#2c3a78);color:#fff;'
               'border-radius:14px;padding:16px 20px;margin-bottom:14px;animation:sobe .4s both}.cab small{letter-spacing:.14em;font-weight:700;'
               'color:#ffb48f;font-size:11px}.cab h1{margin:3px 0 2px;font-size:20px}.cab p{margin:0;color:#c8cdea;font-size:12px}'
               'th:nth-child(8),td:nth-child(8){display:none}body{max-width:1400px;margin:0 auto}</style>')
        h = h.replace('</head><body>', css + '</head><body>' + cab, 1)
    with open(caminho, 'w', encoding='utf-8') as fh:
        fh.write(h)


def gerar_xlsx(res, caminho):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = 'Numeração faltante'
    ws.append([f"Inutilizadas × Domínio — {res['empresa']} · CNPJ {res['cnpj']}"])
    ws['A1'].font = Font(bold=True, size=13)
    ws.append([f"{res['numeros']} número(s) em {res['faixas_dominio']} faixa(s) do relatório do Domínio · portal: "
               + (f"{res['portal']['qtd']} inutilização(ões) ({', '.join(res['portal']['anos'])})" if res['portal']['consultado'] else 'não consultado')])
    ws.append([])
    cab = ['Modelo', 'Série', 'Número inicial', 'Número final', 'Quantidade', 'Situação', 'Protocolo / chave', 'Data da inutilização', 'Observação']
    ws.append(cab)
    for c in ws[4]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F2A5A')
    for f in res['faixas']:
        ws.append([MOD_NOME.get(f['modelo'], f['especie']), f['serie'], f['ini'], f['fim'], f['qtd'], SIT[f['sit']][0], f['prot'], f['data'], f['obs']])
    for col, w in zip('ABCDEFGHI', (9, 7, 14, 14, 11, 40, 48, 20, 90)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'A5'
    r = wb.create_sheet('Resumo')
    r.append(['Situação', 'Números'])
    for k, v in res['situacao'].items():
        r.append([SIT[k][0], v])
    r.append([])
    r.append(['Modelo e série', 'Números'] + [SIT[k][0] for k in ORDEM])
    for s in res['por_serie']:
        r.append([s['nome'], s['total']] + [s['sit'].get(k, 0) for k in ORDEM])
    for c in r[1]:
        c.font = Font(bold=True)
    r.column_dimensions['A'].width = 46
    for row in ws.iter_rows(min_row=5):
        row[8].alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(caminho)


def main_cli(argv):
    def opt(nm, multi=False):
        if nm not in argv:
            return [] if multi else None
        i = argv.index(nm) + 1
        if not multi:
            return argv[i] if i < len(argv) else None
        out = []
        while i < len(argv) and not argv[i].startswith('--'):
            out.append(argv[i])
            i += 1
        return out
    js = opt('--json')
    try:
        dom = ler_dominio(opt('--dominio'))
        portal = []
        if opt('--portal'):
            with open(opt('--portal'), encoding='utf-8') as fh:
                portal = json.load(fh)
        speds = opt('--sped', True)
        idx, info = ler_sped(speds) if speds else (None, [])
        saidas = feitas = None
        if opt('--saidas'):
            with open(opt('--saidas'), encoding='utf-8') as fh:
                saidas = ler_saidas(json.load(fh), dom.get('cnpj', ''))
        if opt('--feitas'):
            with open(opt('--feitas'), encoding='utf-8') as fh:
                feitas = json.load(fh)
        res = conferir(dom, portal, idx, info, saidas, feitas)
        if opt('--html'):
            gerar_html(res, opt('--html'))
        if opt('--html-export'):
            logo = ''
            try:                # roda dentro do núcleo fiscal (fiscal_core é o __main__ no .exe)
                import __main__ as _m
                logo = _m._logo_uri() if hasattr(_m, '_logo_uri') else __import__('fiscal_core')._logo_uri()
            except Exception:  # noqa: BLE001 — sem logo, o arquivo sai igual
                pass
            gerar_html(res, opt('--html-export'), exportar=True, logo=logo)
        if opt('--xlsx'):
            gerar_xlsx(res, opt('--xlsx'))
        out = {k: v for k, v in res.items() if k != 'faixas'}
        out['faixas_n'] = len(res['faixas'])
    except Exception as e:
        out = {'erro': str(e)}
    with open(js, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0


if __name__ == '__main__':
    sys.exit(main_cli(sys.argv[1:]))
