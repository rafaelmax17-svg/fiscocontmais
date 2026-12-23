# -*- coding: utf-8 -*-
"""Controle de Créditos da EFD-Contribuições (2.6.10) — confere o controle de créditos (1100 PIS / 1500 COFINS) do mês
atual com o do mês anterior e, se a equipe pedir, refaz o do mês atual a partir do anterior.

Regra de continuidade (Guia Prático da EFD-Contribuições, registros 1100/1500), para cada crédito
(período de apuração, origem, CNPJ do sucedido, código do crédito):
    mês atual 06/07/08 (crédito apurado)                    = mês anterior 06/07/08
    mês atual 09 (descontado em períodos anteriores)        = mês anterior 09 + 13 (descontado na EFD anterior)
    mês atual 10 (ressarcimento pedido antes)               = mês anterior 10 + 14
    mês atual 11 (compensação declarada antes)              = mês anterior 11 + 15
    mês atual 12 (saldo disponível) = 08 − 09 − 10 − 11      = mês anterior 18 (saldo final)
    crédito que terminou o mês anterior zerado não volta (o PVA recusa saldo disponível igual a zero).
O crédito do próprio mês (período = mês da escrituração) é conferido com o M100/M500, e a soma do campo 13 dos
créditos de meses anteriores com o M200/M600 (crédito descontado de períodos anteriores).
Linhas: q[0] REG, q[1] PER_APU_CRED, q[2] ORIG_CRED, q[3] CNPJ_SUC, q[4] COD_CRED, q[5] VL_CRED_APU, q[6] VL_CRED_EXT_APU,
q[7] VL_TOT_CRED_APU, q[8..10] descontado/ressarcimento/compensação anteriores, q[11] SD_CRED_DISP_EFD, q[12..14] descontado/
ressarcimento/compensação nesta EFD, q[15] VL_CRED_TRANS, q[16] VL_CRED_OUT, q[17] SLD_CRED_FIM.
"""
import json
import efd_corretor as ec

TRIB = (('PIS', '1100', ('1101', '1102'), 'M100', 'M200'), ('COFINS', '1500', ('1501', '1502'), 'M500', 'M600'))
CAMPOS = {7: 'Crédito apurado', 8: 'Descontado antes', 9: 'Ressarcimento antes', 10: 'Compensação antes', 11: 'Saldo disponível'}
_n = ec._num


def _r(v):
    return round(v + 0.0, 2)


def _ord(per):
    return per[2:6] + per[0:2] if len(per) == 6 else per


def _mes_seguinte(per):
    m, a = int(per[0:2]), int(per[2:6])
    return f'{1 if m == 12 else m + 1:02d}{a + 1 if m == 12 else a}'


def _info(L):
    p0 = ec._partes(L[0]['txt']) if L and ec._reg(L[0]) == '0000' else []
    if len(p0) < 9:
        raise ValueError('o arquivo não parece uma EFD-Contribuições (registro 0000 não encontrado)')
    return {'nome': p0[7], 'cnpj': p0[8], 'per': p0[5][2:8], 'ini': p0[5], 'fim': p0[6], 'retificadora': p0[2] == '1'}


def _linhas(L, reg, filhos):
    """[(índice, partes, [índices dos filhos])] do 1100/1500."""
    out = []
    for i, l in enumerate(L):
        if ec._reg(l) == reg:
            q = ec._partes(l['txt'])
            q += [''] * (18 - len(q))
            f, j = [], i + 1
            while j < len(L) and ec._reg(L[j]) in filhos:
                f.append(j)
                j += 1
            out.append((i, q, f))
    return out


def _chave(q):
    return (q[1], q[2], q[3].strip(), q[4])


def _m100(L, reg):
    """crédito do mês por código: disponível, descontado e saldo (soma das linhas do M100/M500)."""
    out = {}
    for l in L:
        if ec._reg(l) == reg:
            q = ec._partes(l['txt'])
            d = out.setdefault(q[1], {'disp': 0.0, 'desc': 0.0, 'sld': 0.0})
            d['disp'] += _n(q[11]) if len(q) > 11 else 0
            d['desc'] += _n(q[13]) if len(q) > 13 else 0
            d['sld'] += _n(q[14]) if len(q) > 14 else 0
    return {k: {kk: _r(vv) for kk, vv in v.items()} for k, v in out.items()}


def _vals(q):
    return [_r(_n(q[k])) for k in range(5, 18)]


def _esperado_do_anterior(L_ant, info_ant, reg, filhos, r100):
    """créditos que o mês atual tem de trazer, montados com o controle do mês anterior (e o M100/M500 dele, se o
    crédito do próprio mês anterior não estiver no 1100/1500)."""
    esp, avisos = {}, []
    linhas = _linhas(L_ant, reg, filhos)
    tem_proprio = set()
    for _i, q, _f in linhas:
        v = _vals(q)          # v[0]=06 … v[12]=18
        if q[1] == info_ant['per']:
            tem_proprio.add(q[4])
        if abs(v[10]) > 0.005 or abs(v[11]) > 0.005:
            avisos.append(f'{reg} {q[1]} código {q[4]}: o mês anterior tem crédito transferido/outras utilizações (campos 16/17); confira esse crédito à mão.')
        saldo = v[12]
        if saldo <= 0.005:
            continue
        esp[_chave(q)] = {'06': v[0], '07': v[1], '08': v[2], '09': _r(v[3] + v[7]), '10': _r(v[4] + v[8]), '11': _r(v[5] + v[9]), '12': saldo}
    for cod, m in _m100(L_ant, r100).items():
        if cod in tem_proprio or m['sld'] <= 0.005:
            continue
        esp[(info_ant['per'], '01', '', cod)] = {'06': m['disp'], '07': 0.0, '08': m['disp'], '09': m['desc'], '10': 0.0, '11': 0.0, '12': m['sld']}
        avisos.append(f'O mês anterior não tem o {reg} do próprio crédito {cod}: usei o {r100} dele (saldo R$ {ec._brl(m["sld"])}).')
    return esp, avisos


def conferir(texto_ant, texto_atual):
    La, _, _ = ec._ler(texto_ant)
    Lb, _, _ = ec._ler(texto_atual)
    ia, ib = _info(La), _info(Lb)
    res = {'empresa': ib['nome'], 'cnpj': ib['cnpj'], 'anterior': ia, 'atual': ib, 'avisos': [], 'bloqueio': '', 'tributos': []}
    if ia['cnpj'][:8] != ib['cnpj'][:8]:
        res['bloqueio'] = f'Os arquivos são de empresas diferentes (CNPJ {ia["cnpj"]} e {ib["cnpj"]}).'
    elif ia['cnpj'] != ib['cnpj']:
        res['avisos'].append(f'CNPJ diferente nos dois arquivos ({ia["cnpj"]} × {ib["cnpj"]}): confira se é a mesma escrituração.')
    if not res['bloqueio'] and _mes_seguinte(ia['per']) != ib['per']:
        res['bloqueio'] = (f'O "mês anterior" é {ia["per"][:2]}/{ia["per"][2:]} e o atual é {ib["per"][:2]}/{ib["per"][2:]}: '
                           'escolha a EFD do mês imediatamente anterior.')
    for trib, reg, filhos, r100, r200 in TRIB:
        esp, av = _esperado_do_anterior(La, ia, reg, filhos, r100)
        res['avisos'] += av
        atual = {_chave(q): (i, q) for i, q, _f in _linhas(Lb, reg, filhos)}
        linhas, n_dif = [], 0
        chaves = sorted(set(esp) | {k for k in atual if k[0] != ib['per']}, key=lambda k: (_ord(k[0]), k[1], k[2], k[3]))
        for k in chaves:
            e = esp.get(k)
            a = atual.get(k)
            va = _vals(a[1]) if a else None
            reg_a = {'06': va[0], '07': va[1], '08': va[2], '09': va[3], '10': va[4], '11': va[5], '12': va[6], '13': va[7], '14': va[8],
                     '15': va[9], '16': va[10], '17': va[11], '18': va[12]} if va else None
            if e and not a:
                st, dif = 'falta', [c for c in ('08', '12')]
            elif a and not e:
                st, dif = 'sobra', ['08', '12']
            else:
                dif = [c for c in ('06', '07', '08', '09', '10', '11', '12') if abs(e[c] - reg_a[c]) > 0.005]
                st = 'diferente' if dif else 'ok'
            if st != 'ok':
                n_dif += 1
            linhas.append({'per': k[0], 'orig': k[1], 'cnpj_suc': k[2], 'cod': k[3], 'status': st, 'campos': dif,
                           'esperado': e, 'atual': reg_a, 'linha': Lb[a[0]]['n'] if a else None})
        # crédito do próprio mês × M100/M500
        m = _m100(Lb, r100)
        proprio = []
        for k, (i, q) in atual.items():
            if k[0] != ib['per']:
                continue
            v = _vals(q)
            mm = m.get(k[3], {'disp': 0.0, 'desc': 0.0, 'sld': 0.0})
            ok = abs(v[2] - mm['disp']) < 0.01 and abs(v[12] - mm['sld']) < 0.01
            proprio.append({'cod': k[3], 'orig': k[1], 'apurado': v[2], 'saldo': v[12], 'm100_disp': mm['disp'], 'm100_sld': mm['sld'], 'ok': ok})
        for cod, mm in m.items():
            if mm['sld'] > 0.005 and not any(p['cod'] == cod for p in proprio):
                proprio.append({'cod': cod, 'orig': '01', 'apurado': 0.0, 'saldo': 0.0, 'm100_disp': mm['disp'], 'm100_sld': mm['sld'], 'ok': False, 'falta': True})
        # conferências internas do mês atual
        checks = []
        soma13 = 0.0
        for k, (i, q) in atual.items():
            v = _vals(q)
            if abs(v[6] - _r(v[2] - v[3] - v[4] - v[5])) > 0.01:
                checks.append(f'{reg} {k[0]} código {k[3]}: saldo disponível (12) R$ {ec._brl(v[6])} ≠ apurado − utilizado antes (R$ {ec._brl(v[2] - v[3] - v[4] - v[5])}).')
            if abs(v[12] - _r(v[6] - sum(v[7:12]))) > 0.01:
                checks.append(f'{reg} {k[0]} código {k[3]}: saldo final (18) R$ {ec._brl(v[12])} ≠ disponível − utilizado no mês (R$ {ec._brl(v[6] - sum(v[7:12]))}).')
            if v[6] <= 0.005:
                checks.append(f'{reg} {k[0]} código {k[3]}: saldo disponível zerado — o PVA recusa (o crédito não deveria estar no arquivo).')
            if sum(v[7:12]) > v[6] + 0.01:
                checks.append(f'{reg} {k[0]} código {k[3]}: utilizou R$ {ec._brl(sum(v[7:12]))}, mais que o disponível (R$ {ec._brl(v[6])}).')
            if k[0] != ib['per']:
                soma13 += v[7]
        m200 = next((ec._partes(l['txt']) for l in Lb if ec._reg(l) == r200), None)
        desc_ant = _r(_n(m200[3])) if m200 else 0.0
        if abs(_r(soma13) - desc_ant) > 0.01:
            checks.append(f'Crédito de meses anteriores descontado no {reg} (campo 13): R$ {ec._brl(soma13)} · no {r200}: R$ {ec._brl(desc_ant)}.')
        saldo_ant = _r(sum(e['12'] for e in esp.values()))
        saldo_atual = _r(sum(_vals(q)[6] for k, (i, q) in atual.items() if k[0] != ib['per']))
        res['tributos'].append({'trib': trib, 'reg': reg, 'linhas': linhas, 'diferencas': n_dif, 'proprio': proprio, 'checks': checks,
                                'saldo_fim_anterior': saldo_ant, 'saldo_ini_atual': saldo_atual, 'desc_anteriores': desc_ant, 'soma13': _r(soma13),
                                'saldo_fim_atual': _r(sum(_vals(q)[12] for i, q in atual.values()))})
    res['ok'] = not res['bloqueio'] and all(t['diferencas'] == 0 and not t['checks'] and all(p['ok'] for p in t['proprio']) for t in res['tributos'])
    return res


def corrigir(texto_ant, texto_atual):
    """refaz o 1100/1500 do mês atual a partir do mês anterior: créditos de meses anteriores com o histórico certo
    (o que o mês atual usou de cada um fica, limitado ao disponível), crédito do próprio mês pelo M100/M500,
    M200/M600 e M205/M605 acompanhando o crédito descontado de meses anteriores, contadores refeitos."""
    import efd_itens_xml as ex
    conf = conferir(texto_ant, texto_atual)
    if conf['bloqueio']:
        raise ValueError(conf['bloqueio'])
    La, _, _ = ec._ler(texto_ant)
    Lb, eol, termina = ec._ler(texto_atual)
    ia, ib = _info(La), _info(Lb)
    acoes, pend = [], []
    for trib, reg, filhos, r100, r200 in TRIB:
        esp, _av = _esperado_do_anterior(La, ia, reg, filhos, r100)
        linhas = _linhas(Lb, reg, filhos)
        atual = {_chave(q): (i, q, f) for i, q, f in linhas}
        if not linhas and not esp and not _m100(Lb, r100):
            continue
        pos = linhas[0][0] if linhas else None
        if pos is None:              # sem 1100/1500 no arquivo: entra antes do primeiro registro do bloco 1 depois dele
            alvo = [i for i, l in enumerate(Lb) if ec._reg(l)[0] == '1' and ec._reg(l) > reg and ec._reg(l) != '1001']
            pos = alvo[0] if alvo else next(i for i, l in enumerate(Lb) if ec._reg(l) == '1990')
        novos = []
        for k in sorted(esp, key=lambda k: (_ord(k[0]), k[1], k[2], k[3])):
            e = esp[k]
            a = atual.get(k)
            uso = [_r(_n(a[1][c])) for c in range(12, 17)] if a else [0.0] * 5
            excesso = _r(sum(uso) - e['12'])
            if excesso > 0.005:              # usou mais do que tinha: tira primeiro do descontado (13)
                for c in range(5):
                    tira = min(uso[c], excesso)
                    uso[c] = _r(uso[c] - tira)
                    excesso = _r(excesso - tira)
                pend.append(f'{reg} {k[0]} código {k[3]}: o mês atual usava mais crédito do que o disponível; o uso foi limitado a R$ {ec._brl(e["12"])}.')
            q = [reg, k[0], k[1], k[2], k[3], ec._fmt(e['06']), ec._fmt(e['07']), ec._fmt(e['08']), ec._fmt(e['09']), ec._fmt(e['10']),
                 ec._fmt(e['11']), ec._fmt(e['12'])] + [ec._fmt(x) for x in uso] + [ec._fmt(_r(e['12'] - sum(uso)))]
            txt = ec._monta(q)
            antes = Lb[a[0]]['txt'] if a else None
            novos.append(({'n': Lb[a[0]]['n'] if a else None, 'txt': txt, 'novo': not a}, [Lb[j] for j in a[2]] if a else []))
            if antes != txt:
                acoes.append({'trib': trib, 'tipo': 'alterado' if a else 'incluido', 'registro': reg, 'per': k[0], 'cod': k[3], 'antes': antes or '(não existia)', 'depois': txt,
                              'motivo': 'Histórico do crédito acertado pelo mês anterior (apurado, utilizado antes e saldo disponível = saldo final do mês anterior).'
                              if a else 'Crédito com saldo no fim do mês anterior que não estava no controle do mês atual.'})
        for k, (i, q, f) in atual.items():
            if k[0] != ib['per'] and k not in esp:
                acoes.append({'trib': trib, 'tipo': 'removido', 'registro': reg, 'per': k[0], 'cod': k[3], 'antes': Lb[i]['txt'], 'depois': '(registro removido)',
                              'motivo': 'O mês anterior não tem saldo deste crédito (não existe ou terminou zerado).'})
        # crédito do próprio mês pelo M100/M500
        m = _m100(Lb, r100)
        proprios = []
        for k, (i, q, f) in sorted(atual.items(), key=lambda x: (x[0][1], x[0][2], x[0][3])):
            if k[0] != ib['per']:
                continue
            mm = m.get(k[3])
            v = _vals(q)
            if mm and (abs(v[2] - mm['disp']) > 0.005 or abs(v[12] - mm['sld']) > 0.005):
                outros = _r(sum(v[8:12]))
                nq = list(q[:18])
                nq[5], nq[6], nq[7] = ec._fmt(mm['disp']), ec._fmt(0), ec._fmt(mm['disp'])
                nq[8] = nq[9] = nq[10] = ec._fmt(0)
                nq[11], nq[12] = ec._fmt(mm['disp']), ec._fmt(mm['desc'])
                nq[17] = ec._fmt(_r(mm['disp'] - mm['desc'] - outros))
                acoes.append({'trib': trib, 'tipo': 'alterado', 'registro': reg, 'per': k[0], 'cod': k[3], 'antes': Lb[i]['txt'], 'depois': ec._monta(nq),
                              'motivo': f'Crédito do próprio mês igual ao {r100} (disponível R$ {ec._brl(mm["disp"])}, descontado R$ {ec._brl(mm["desc"])}).'})
                proprios.append(({'n': Lb[i]['n'], 'txt': ec._monta(nq), 'novo': False}, [Lb[j] for j in f]))
            elif mm is None and v[6] <= 0.005:
                acoes.append({'trib': trib, 'tipo': 'removido', 'registro': reg, 'per': k[0], 'cod': k[3], 'antes': Lb[i]['txt'], 'depois': '(registro removido)',
                              'motivo': f'Crédito do próprio mês zerado e sem {r100}.'})
            else:
                proprios.append((Lb[i], [Lb[j] for j in f]))
        tem = {k[3] for k in atual if k[0] == ib['per']}
        for cod, mm in sorted(m.items()):
            if cod not in tem and mm['disp'] > 0.005 and mm['sld'] > 0.005:
                txt = ec._monta([reg, ib['per'], '01', '', cod, ec._fmt(mm['disp']), ec._fmt(0), ec._fmt(mm['disp']), ec._fmt(0), ec._fmt(0), ec._fmt(0),
                                 ec._fmt(mm['disp']), ec._fmt(mm['desc']), ec._fmt(0), ec._fmt(0), ec._fmt(0), ec._fmt(0), ec._fmt(mm['sld'])])
                proprios.append(({'n': None, 'txt': txt, 'novo': True}, []))
                acoes.append({'trib': trib, 'tipo': 'incluido', 'registro': reg, 'per': ib['per'], 'cod': cod, 'antes': '(não existia)', 'depois': txt,
                              'motivo': f'Crédito do próprio mês com saldo no {r100} que não estava no controle.'})
        bloco = []
        for lin, fil in novos + proprios:
            bloco.append(lin)
            bloco += fil
        tirar = {i for i, q, f in linhas} | {j for i, q, f in linhas for j in f}
        Lb = Lb[:pos] + bloco + [l for k2, l in enumerate(Lb) if k2 >= pos and k2 not in tirar]
        # M200/M600: crédito descontado de meses anteriores = soma do campo 13 dos créditos de meses anteriores
        soma13 = _r(sum(_n(ec._partes(l['txt'])[12]) for l in Lb if ec._reg(l) == reg and ec._partes(l['txt'])[1] != ib['per']))
        i200 = next((i for i, l in enumerate(Lb) if ec._reg(l) == r200), None)
        if i200 is not None:
            q = ec._partes(Lb[i200]['txt'])
            if abs(_n(q[3]) - soma13) > 0.005:
                antes = Lb[i200]['txt']
                q[3] = ec._fmt(soma13)
                dev = _r(_n(q[1]) - _n(q[2]) - soma13)
                if dev < -0.005:
                    pend.append(f'{r200}: o crédito descontado ficou maior que a contribuição do mês; confira a apuração no PVA.')
                    dev = 0.0
                q[4] = ec._fmt(dev)
                q[7] = ec._fmt(max(0.0, _r(dev - _n(q[5]) - _n(q[6]))))
                q[12] = ec._fmt(_r(_n(q[7]) + _n(q[11])))
                Lb[i200]['txt'] = ec._monta(q)
                acoes.append({'trib': trib, 'tipo': 'alterado', 'registro': r200, 'per': ib['per'], 'cod': '', 'antes': antes, 'depois': Lb[i200]['txt'],
                              'motivo': f'Crédito descontado de meses anteriores igual ao controle ({reg}, campo 13): R$ {ec._brl(soma13)}; contribuição a recolher refeita.'})
    ex._acerta_m205(Lb, ex._regime(Lb))
    Lb = ec._recontar(Lb, [])
    novo = ec._escrever(Lb, eol, termina)
    depois = conferir(texto_ant, novo)
    return novo, {'acoes': acoes, 'pendencias': pend, 'antes': conf, 'depois': depois}


def rodar(ant_path, atual_path, json_path, saida_path=None):
    with open(ant_path, 'r', encoding='latin-1', newline='') as fh:
        ta = fh.read()
    with open(atual_path, 'r', encoding='latin-1', newline='') as fh:
        tb = fh.read()
    if saida_path:
        novo, res = corrigir(ta, tb)
        with open(saida_path, 'w', encoding='latin-1', newline='') as fh:
            fh.write(novo)
        res['saida'] = saida_path
    else:
        res = conferir(ta, tb)
    with open(json_path, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, ensure_ascii=False)
    return res
