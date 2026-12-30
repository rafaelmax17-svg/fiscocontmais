param([string]$Entrada)
# FiscoCont+ · lança o ICMS Antecipado (DARE 1658 pago) no Domínio Escrita Fiscal
# Tela: Movimentos › Outros › Impostos Lançados › Estadual ("Outros Lançamentos (Lançados Estaduais)").
# O Domínio roda pelo GraphOn AppController (as telas chegam como imagem), então o robô usa só o teclado e confere cada
# passo lendo a tela (OCR do Windows). Se algo não bate, cancela o registro (Alt+C) e para. Nunca grava o que não conferiu.
# Caminho do teclado (testado na tela): Alt+N → Tab Data → Tab Ajuste (41) → Tab Valor → Tab Observação → Tab Ajuste no SPED
# (digitar "RO020003" escolhe o item) → Tab Gravar → Tab Cancelar → Tab aba Geral → seta → (aba Complementar, foco no
# Número Guia - DAR) → Tab Número de parcelas → Tab Código de receita (vem 1212, digitar troca) → Alt+G.
# Depois do Gravar o Domínio já abre o próximo registro em branco.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Ev($o) {
  $j = ($o | ConvertTo-Json -Compress -Depth 6)
  [Console]::Out.WriteLine('@@' + $j); [Console]::Out.Flush()
}

$cfg = Get-Content -Raw -Encoding UTF8 -LiteralPath $Entrada | ConvertFrom-Json

Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
public static class RB {
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern short VkKeyScan(char c);
  [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint c, uint t);
  [DllImport("user32.dll")] public static extern short GetKeyState(int k);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll", SetLastError = true)] public static extern uint SendInput(uint n, INPUT[] i, int size);

  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L; public int T; public int R; public int B; }
  [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] public struct INPUTU { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTU u; }

  public class Jan { public IntPtr H; public string Titulo; public uint Pid; public long Area; }
  // janelas visíveis; sem título só as grandes (o AppController pode desenhar o título dentro da imagem)
  public static List<Jan> Janelas() {
    var l = new List<Jan>();
    EnumWindows((h, p) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(512); GetWindowText(h, sb, 512);
      string t = sb.ToString();
      RECT r; GetWindowRect(h, out r);
      long area = (long)Math.Max(0, r.R - r.L) * Math.Max(0, r.B - r.T);
      if (t.Length == 0 && area < 300L * 200L) return true;
      uint pid; GetWindowThreadProcessId(h, out pid);
      l.Add(new Jan { H = h, Titulo = t, Pid = pid, Area = area });
      return true;
    }, IntPtr.Zero);
    return l;
  }
  // menor distância de edição entre "agulha" e qualquer trecho do texto (para conferir rótulos lidos pelo OCR)
  public static int Dist(string tela, string agulha) {
    int m = agulha.Length, n = tela.Length;
    if (m == 0) return 0;
    var ant = new int[m + 1]; var cur = new int[m + 1];
    for (int i = 0; i <= m; i++) ant[i] = i;
    int melhor = m;
    for (int j = 1; j <= n; j++) {
      cur[0] = 0;
      for (int i = 1; i <= m; i++) {
        int c = agulha[i - 1] == tela[j - 1] ? 0 : 1;
        cur[i] = Math.Min(Math.Min(ant[i] + 1, cur[i - 1] + 1), ant[i - 1] + c);
      }
      if (cur[m] < melhor) melhor = cur[m];
      var t = ant; ant = cur; cur = t;
    }
    return melhor;
  }
  public static uint PidDaFrente() { uint pid; GetWindowThreadProcessId(GetForegroundWindow(), out pid); return pid; }
  public static bool Frente(IntPtr h) {
    if (IsIconic(h)) { ShowWindow(h, 9); Thread.Sleep(400); }
    uint pid;
    uint fg = GetWindowThreadProcessId(GetForegroundWindow(), out pid);
    uint eu = GetCurrentThreadId();
    bool lig = fg != 0 && fg != eu && AttachThreadInput(eu, fg, true);
    BringWindowToTop(h); SetForegroundWindow(h);
    if (lig) AttachThreadInput(eu, fg, false);
    Thread.Sleep(500);
    return GetForegroundWindow() == h;
  }
  static void K(ushort vk, bool solta) {
    var i = new INPUT[1];
    i[0].type = 1;
    i[0].u.ki.wVk = vk;
    i[0].u.ki.wScan = (ushort)MapVirtualKey(vk, 0);
    uint f = solta ? 2u : 0u;
    if (vk == 0x25 || vk == 0x26 || vk == 0x27 || vk == 0x28 || vk == 0x2E || vk == 0x2D || vk == 0x24 || vk == 0x23) f |= 1u;
    i[0].u.ki.dwFlags = f;
    SendInput(1, i, Marshal.SizeOf(typeof(INPUT)));
  }
  public static void Tecla(ushort vk, int ms) { K(vk, false); Thread.Sleep(30); K(vk, true); Thread.Sleep(ms); }
  public static void ComAlt(ushort vk, int ms) { K(0x12, false); Thread.Sleep(60); Tecla(vk, 60); K(0x12, true); Thread.Sleep(ms); }
  // digita com as teclas do teclado (maiúsculas com Shift: o AppController perde a caixa quando o texto vai como Unicode)
  public static bool Texto(string s, int ms) {
    bool caps = (GetKeyState(0x14) & 1) != 0;
    foreach (char c in s) {
      short v = VkKeyScan(c);
      if (v == -1) return false;
      ushort vk = (ushort)(v & 0xff);
      int mods = (v >> 8) & 0xff;
      bool shift = (mods & 1) != 0;
      if (caps && char.IsLetter(c)) shift = !shift;
      if (shift) K(0x10, false);
      if ((mods & 2) != 0) K(0x11, false);
      if ((mods & 4) != 0) K(0x12, false);
      Tecla(vk, 25);
      if ((mods & 4) != 0) K(0x12, true);
      if ((mods & 2) != 0) K(0x11, true);
      if (shift) K(0x10, true);
      Thread.Sleep(ms);
    }
    return true;
  }
}
"@

[void][RB]::SetProcessDPIAware()

# ---------------------------------------------------------------- OCR do Windows (Windows.Media.Ocr)
$script:ocr = $null
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
  $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Foundation.IAsyncOperation`1, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Storage.Streams.RandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
  $null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
  $script:asTaskG = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
      $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  $script:ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  if ($null -eq $script:ocr) {
    foreach ($tag in @('pt-BR', 'pt', 'en-US')) {
      $lg = New-Object Windows.Globalization.Language($tag)
      if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lg)) { $script:ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lg); break }
    }
  }
} catch { $script:ocr = $null }
if ($null -eq $script:ocr) {
  Ev @{ tipo = 'erro'; erro = 'O leitor de tela do Windows (OCR) não está disponível neste computador. Sem ele o sistema não consegue conferir o que digita no Domínio.' }
  exit 3
}

function Await($op, [Type]$t) {
  $task = $script:asTaskG.MakeGenericMethod($t).Invoke($null, @($op))
  [void]$task.Wait(-1)
  return $task.Result
}

$script:tmp = Join-Path ([IO.Path]::GetTempPath()) ('fc_dom_' + [Guid]::NewGuid().ToString('N') + '.png')
$script:ultimaTela = ''
$script:ultimaEscala = 1
$script:ultimaOcr = $null
$script:ultimaGeo = $null

# $recorte (opcional): só um pedaço da tela, em pixels da tela (@{ X; Y; W; H })
function LerTela([IntPtr]$h, [int]$fx = 0, $recorte = $null) {
  $r = New-Object RB+RECT
  [void][RB]::GetWindowRect($h, [ref]$r)
  $x0 = $r.L; $y0 = $r.T; $w = $r.R - $r.L; $a = $r.B - $r.T
  if ($recorte) { $x0 = [int]$recorte.X; $y0 = [int]$recorte.Y; $w = [int]$recorte.W; $a = [int]$recorte.H }
  if ($w -lt 50 -or $a -lt 50) { return '' }
  $bmp = New-Object System.Drawing.Bitmap($w, $a)
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($x0, $y0, 0, 0, $bmp.Size)
  $g.Dispose()
  # telas pequenas: amplia 2x (o texto do Domínio é miúdo e o OCR lê melhor)
  $f = 1
  if ($w -lt 2200) { $f = 3 } elseif ($w -lt 3300) { $f = 2 }
  if ($fx -gt 0) { $f = $fx }
  # o OCR do Windows não lê imagens com mais de 10000 px de lado
  $f = [Math]::Max(1, [Math]::Min($f, [Math]::Min([Math]::Floor(9900 / $w), [Math]::Floor(9900 / $a))))
  $script:ultimaEscala = $f
  if ($f -gt 1) {
    $b2 = New-Object System.Drawing.Bitmap(($w * $f), ($a * $f))
    $g2 = [System.Drawing.Graphics]::FromImage($b2)
    $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g2.DrawImage($bmp, 0, 0, ($w * $f), ($a * $f))
    $g2.Dispose(); $bmp.Dispose(); $bmp = $b2
  }
  $bmp.Save($script:tmp, [System.Drawing.Imaging.ImageFormat]::Png)
  $bmp.Dispose()
  $sf = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($script:tmp)) ([Windows.Storage.StorageFile])
  $st = Await ($sf.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  try {
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($st)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $sb = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($script:ocr.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
  } finally { $st.Dispose() }
  $txt = (($res.Lines | ForEach-Object { $_.Text }) -join "`n")
  $script:ultimaTela = $txt
  $script:ultimaOcr = $res
  $script:ultimaGeo = @{ x0 = $x0; y0 = $y0; f = $f }
  return $txt
}

# Onde está a janela "Outros Lançamentos" na última leitura da tela inteira: do título até os botões Cancelar/Gravar.
# Lendo só esse pedaço ampliado, o OCR lê melhor os campos estreitos (data e valor encostados na borda).
function AreaDaJanelaLanc() {
  try {
    $res = $script:ultimaOcr; $g = $script:ultimaGeo
    if (-not $res -or -not $g) { return $null }
    $tit = $null; $btn = $null
    foreach ($ln in @($res.Lines | ForEach-Object { $_ })) {
      # a lista de palavras do OCR (WinRT) não aceita índice no PowerShell: vira um array comum antes
      $ws = @($ln.Words | ForEach-Object { $_ })
      if ($ws.Count -lt 1) { continue }
      $n = Norm ([string]$ln.Text)
      if (-not $tit -and $n.Contains((Norm 'Outros Lanc'))) { $tit = $ws[0].BoundingRect }
      if ($n -eq (Norm 'Cancelar') -or $n -eq (Norm 'Gravar')) {
        $wd = $ws[$ws.Count - 1].BoundingRect
        if (-not $btn -or ([double]$wd.X + [double]$wd.Width) -gt ([double]$btn.X + [double]$btn.Width)) { $btn = $wd }
      }
    }
    if (-not $tit -or -not $btn) { return $null }
    $f = [double]$g.f
    $L = [int]$g.x0 + [int]([double]$tit.X / $f) - 40
    $T = [int]$g.y0 + [int]([double]$tit.Y / $f) - 30
    $R = [int]$g.x0 + [int](([double]$btn.X + [double]$btn.Width) / $f) + 60
    $W = $R - $L
    if ($W -lt 200) { return $null }
    return @{ X = $L; Y = $T; W = $W; H = [int]($W * 0.6) }
  } catch { return $null }
}

# Confere a tela e, se faltar algo, lê de novo: só a janela de lançamentos ampliada (3x e 2x) e a tela inteira em outro
# tamanho. Cada item vale se aparecer em qualquer uma das leituras (a tela é a mesma; só a leitura muda).
function ConfereTela([scriptblock]$faltando) {
  $leituras = @(LerTela $script:dom.tela)
  $falta = @(& $faltando $leituras)
  if (-not $falta.Count) { return @() }
  $area = AreaDaJanelaLanc
  $tent = @()
  if ($area) { $tent += @(@{ f = 3; a = $area }, @{ f = 2; a = $area }) }
  $tent += @(@{ f = $(if ($script:ultimaEscala -eq 2) { 3 } else { 2 }); a = $null })
  foreach ($tt in $tent) {
    # a releitura é só uma ajuda: se ela falhar, fica valendo o que já foi lido
    try { $leituras += [string](LerTela $script:dom.tela $tt.f $tt.a) } catch { continue }
    $falta = @(& $faltando $leituras)
    if (-not $falta.Count) { break }
  }
  if ($falta.Count) { $script:ultimaTela = ($leituras -join "`n----- (nova leitura) -----`n") }
  return $falta
}
function NaLeitura($leituras, [scriptblock]$teste) { foreach ($l in $leituras) { if (& $teste $l) { return $true } }; return $false }

# compara sem acento, sem espaço e sem as trocas comuns do OCR (O/0, I/L/1, S/5, B/8, ponto/vírgula)
function Norm([string]$s) {
  if ($null -eq $s) { return '' }
  $d = $s.Normalize([Text.NormalizationForm]::FormD)
  $sb = New-Object Text.StringBuilder
  foreach ($c in $d.ToCharArray()) {
    if ([Globalization.CharUnicodeInfo]::GetUnicodeCategory($c) -ne [Globalization.UnicodeCategory]::NonSpacingMark) { [void]$sb.Append($c) }
  }
  $t = ($sb.ToString().ToUpperInvariant() -replace '\s', '')
  return $t.Replace('O', '0').Replace('Q', '0').Replace('D', '0').Replace('I', '1').Replace('L', '1').Replace('|', '1').Replace('!', '1').Replace('S', '5').Replace('B', '8') -replace '[^A-Z0-9]', ''
}
function Tem([string]$tela, [string]$s) { return (Norm $tela).Contains((Norm $s)) }
# rótulos e descrições: aceita até ~1 erro de leitura a cada 6 letras (números e códigos continuam exatos)
function Parece([string]$tela, [string]$s) {
  $a = Norm $s
  return ([RB]::Dist((Norm $tela), $a) -le [Math]::Max(1, [Math]::Floor($a.Length / 6)))
}
# guarda a última imagem lida e o texto, para conferir depois o que deu errado
# Data na tela: o OCR às vezes lê a barra como "1" ou "7" no campo de data estreito do Domínio (ex.: "04/1112026" para 04/11/2026)
function TemData([string]$tela, [string]$d8) {
  if (Tem $tela $d8) { return $true }
  $p = $d8.Substring(0, 2) + '[17]?' + $d8.Substring(2, 2) + '[17]?' + $d8.Substring(4, 4)
  if ([regex]::IsMatch((Norm $tela), $p)) { return $true }
  # o "0/" do dia às vezes vira uma letra só (ex.: "1 W1112026" para 10/11/2026): numa linha curta, mês e ano exatos
  # e o dia com no máximo 1 erro de leitura. A data de hoje (relógio do Windows na tela) não conta.
  $hoje = Norm (Get-Date -Format 'ddMMyyyy')
  $dia = $d8.Substring(0, 2)
  $fim = $d8.Substring(2, 2) + '[17]?' + $d8.Substring(4, 4) + '$'
  foreach ($ln in ($tela -split "`n")) {
    $n = Norm $ln
    if ($n.Length -lt 8 -or $n.Length -gt 12 -or $n -eq $hoje) { continue }
    $m = [regex]::Match($n, '^(.{1,4}?)' + $fim)
    if (-not $m.Success) { continue }
    $pre = $m.Groups[1].Value
    if ($pre[0] -ne $dia[0] -and $pre.Length -gt 1 -and $pre[1] -ne $dia[1]) { continue }
    if ([RB]::Dist($pre, $dia) -le 1) { return $true }
  }
  return $false
}

function GuardaErro([string]$txt) {
  if (-not $cfg.pastaErro) { return '' }
  try {
    New-Item -ItemType Directory -Force -Path $cfg.pastaErro | Out-Null
    $nome = 'dominio-erro-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
    if (Test-Path -LiteralPath $script:tmp) { Copy-Item -LiteralPath $script:tmp -Destination (Join-Path $cfg.pastaErro ($nome + '.png')) -Force }
    [IO.File]::WriteAllText((Join-Path $cfg.pastaErro ($nome + '.txt')), [string]$txt, (New-Object System.Text.UTF8Encoding($false)))
    return (Join-Path $cfg.pastaErro ($nome + '.png'))
  } catch { return '' }
}

# ---------------------------------------------------------------- janela do Domínio
$script:dom = $null
function SemAcento([string]$s) {
  $d = ([string]$s).Normalize([Text.NormalizationForm]::FormD)
  $sb = New-Object Text.StringBuilder
  foreach ($c in $d.ToCharArray()) { if ([Globalization.CharUnicodeInfo]::GetUnicodeCategory($c) -ne [Globalization.UnicodeCategory]::NonSpacingMark) { [void]$sb.Append($c) } }
  return $sb.ToString().ToUpperInvariant()
}
function NomeProc([uint32]$id) {
  try { $pr = Get-Process -Id $id -ErrorAction Stop; $c = ''; try { $c = [string]$pr.Path } catch {}; return ($pr.ProcessName + ' ' + $c).ToLowerInvariant() } catch { return '' }
}
# A janela do Domínio: no AppController (GraphOn) o título pode vir com prefixo ou sem acento, então procura "ESCRITA FISCAL"
# em qualquer parte do título (sem acento), preferindo as janelas do appcontroller/dominio e descartando navegadores e o FiscoCont+.
$script:janelasVistas = @()
function AchaDominio() {
  $js = @([RB]::Janelas())
  $cands = @()
  foreach ($j in $js) {
    $t = SemAcento $j.Titulo
    $pn = NomeProc $j.Pid
    if ($pn -match '^(chrome|msedge|firefox|opera|brave|iexplore|fiscocont|explorer|code|winword|excel)') { continue }
    $nota = 0
    if ($t -match 'ESCRITA\s*FISCAL') { $nota += 10 }
    if ($t -match 'DOMINIO') { $nota += 3 }
    if ($pn -match 'appcontroller|graphon|dominio') { $nota += 5 }
    if ($nota -ge 5) { $cands += [pscustomobject]@{ j = $j; nota = $nota; area = $j.Area } }
  }
  if (-not $cands.Count) {
    $script:janelasVistas = @($js | ForEach-Object { '{0} [{1}]' -f $(if ($_.Titulo) { $_.Titulo } else { '(sem título)' }), ((NomeProc $_.Pid) -split ' ')[0] } | Select-Object -First 25)
    return $null
  }
  $p = ($cands | Sort-Object -Property @{ Expression = 'nota'; Descending = $true }, @{ Expression = 'area'; Descending = $true } | Select-Object -First 1).j
  # se a tela de lançamentos vier como janela própria, é ela que se lê; senão, a janela do Domínio (a tela fica dentro)
  $d = $js | Where-Object { $_.Pid -eq $p.Pid -and (SemAcento $_.Titulo) -match 'ESTADUAIS' } | Select-Object -First 1
  return @{ principal = $p.H; tela = $(if ($d) { $d.H } else { $p.H }); pid = $p.Pid }
}
function NaFrente() { return ([RB]::PidDaFrente() -eq $script:dom.pid) }
function Confere() {
  if (-not (NaFrente)) { throw 'PAROU: outra janela ficou na frente do Domínio (clicar fora dele para o sistema).' }
}

$TAB = 0x09; $DIR = 0x27
function Tab([int]$n = 1, [int]$ms = 350) { for ($k = 0; $k -lt $n; $k++) { Confere; [RB]::Tecla($TAB, $ms) } }
function Dig([string]$s) { Confere; if (-not [RB]::Texto($s, 20)) { throw "não consegui digitar ""$s"" com o teclado deste computador" } }

$script:emEdicao = $false
function Descartar() {
  if ($script:emEdicao -and (NaFrente)) { [RB]::ComAlt(0x43, 1200) }   # Alt+C = Cancelar
  $script:emEdicao = $false
}

# ---------------------------------------------------------------- início
$script:dom = AchaDominio
if (-not $script:dom) { Ev @{ tipo = 'erro'; erro = 'Não encontrei a janela do Domínio Escrita Fiscal neste computador.'; tela = ('Janelas abertas: ' + ($script:janelasVistas -join ' | ')) }; exit 2 }
if (-not [RB]::Frente($script:dom.principal)) {
  Start-Sleep -Milliseconds 600
  if (-not (NaFrente)) { [void][RB]::Frente($script:dom.principal) }
  if (-not (NaFrente)) { Ev @{ tipo = 'erro'; erro = 'Não consegui trazer o Domínio para a frente. Clique no Domínio e tente de novo.' }; exit 2 }
}
Start-Sleep -Milliseconds 700

$tela = LerTela $script:dom.principal
if ($script:dom.tela -ne $script:dom.principal) { $tela = $tela + "`n" + (LerTela $script:dom.tela) }
if (-not ((Tem $tela 'Outros Lançamentos') -and (Tem $tela 'Estaduais'))) {
  Ev @{ tipo = 'erro'; erro = 'A tela "Outros Lançamentos (Lançados Estaduais)" não está aberta no Domínio. Abra em Movimentos › Outros › Impostos Lançados › Estadual e tente de novo.'; tela = $tela }
  exit 2
}
if (-not (Tem $tela 'Novo')) {
  Ev @{ tipo = 'erro'; erro = 'A tela de lançamentos está com um registro em edição. Grave ou cancele esse registro no Domínio e tente de novo.'; tela = $tela }
  exit 2
}
# Competência na tela (ex.: "Dez/2026"). O OCR troca a barra por 1/7 e o Z por 2 ("Dez12026", "De2/2026"); aceita também o mês
# por extenso ("Dezembro/2026") e o número logo depois de "Competência" ("Competência: 12/2026"). Sem achar, lê de novo em outra escala.
$MESES = @('JANEIRO', 'FEVEREIRO', 'MARCO', 'ABRIL', 'MAIO', 'JUNHO', 'JULHO', 'AGOSTO', 'SETEMBRO', 'OUTUBRO', 'NOVEMBRO', 'DEZEMBRO')
function PadraoLetras([string]$s) {
  $o = ''
  foreach ($c in (Norm $s).ToCharArray()) {
    $o += switch ($c) { 'Z' { '[Z2]' } '2' { '[Z2]' } 'E' { '[E3]' } 'A' { '[A4]' } 'G' { '[G6]' } 'T' { '[T7]' } 'U' { '[UV]' } 'V' { '[UV]' } default { [regex]::Escape([string]$c) } }
  }
  return $o
}
function TemCompetencia([string]$tela) {
  if (-not $cfg.competencia) { return $true }
  if (Tem $tela $cfg.competencia) { return $true }
  $mm = [string]$cfg.mm; $ano = [string]$cfg.ano
  if (-not $mm -or -not $ano) { return $false }
  $cano = Norm $ano
  $sep = '[17]?'
  $abrev = PadraoLetras (($cfg.competencia -split '/')[0])
  $ext = PadraoLetras $MESES[[int]$mm - 1]
  $num = Norm $mm
  foreach ($ln in ($tela -split "`n")) {
    $n = Norm $ln
    if ([regex]::IsMatch($n, '(' + $ext + '|' + $abrev + ')' + $sep + [regex]::Escape($cano))) { return $true }
    if ([regex]::IsMatch($n, (Norm 'COMPET') + '[A-Z0-9]{0,8}?' + [regex]::Escape($num) + $sep + [regex]::Escape($cano))) { return $true }
  }
  return $false
}
if (-not (TemCompetencia $tela)) {
  $outra = if ($script:ultimaEscala -ge 3) { 2 } else { 3 }
  $tela2 = LerTela $script:dom.principal $outra
  if ($script:dom.tela -ne $script:dom.principal) { $tela2 = $tela2 + "`n" + (LerTela $script:dom.tela $outra) }
  if (TemCompetencia $tela2) { $tela = $tela + "`n" + $tela2 }
  else {
    $img = GuardaErro ($tela + "`n----- releitura -----`n" + $tela2)
    Ev @{ tipo = 'erro'; erro = "O Domínio não está na competência $($cfg.competencia). Troque a competência no Domínio e tente de novo."; tela = $tela; motivo = 'competencia'; imagem = $img }
    exit 2
  }
}
if (-not $cfg.ignorarEmpresa -and $cfg.palavras) {
  $ok = $false
  foreach ($p in $cfg.palavras) { if (Tem $tela $p) { $ok = $true; break } }
  if (-not $ok) { Ev @{ tipo = 'erro'; erro = 'empresa'; tela = $tela; motivo = 'empresa' }; exit 2 }
}
Ev @{ tipo = 'pronto' }

$precisaNovo = $true
$i = 0
try {
  foreach ($x in $cfg.itens) {
    $i++
    Ev @{ tipo = 'item'; i = $i; nr = $x.nr }
    if ($precisaNovo) { Confere; [RB]::ComAlt(0x4E, 1400) }   # Alt+N = Novo
    $script:emEdicao = $true
    $precisaNovo = $false

    # aba Geral
    Tab 1 400
    Dig $x.data8; Tab 1 400
    Dig '41'; Tab 1 900
    Dig $x.valor; Tab 1 400
    Dig $x.obs; Tab 1 500
    Dig 'RO020003'; Start-Sleep -Milliseconds 900
    # 1 Tab: o foco sai do Ajuste no SPED (vai para o botão Gravar, sem apertar) — com o campo selecionado (azul) o OCR não lê
    Tab 1 600
    Confere
    $falta = @(ConfereTela {
      param($ls)
      $f = @()
      if (-not (NaLeitura $ls { param($t) TemData $t $x.data8 })) { $f += $x.data }
      foreach ($s in @($x.valor, $x.nr)) { if (-not (NaLeitura $ls { param($t) Tem $t $s })) { $f += $s } }   # números: exatos
      if (-not (NaLeitura $ls { param($t) Parece $t 'RECOLHIMENTOS ANTECIPADOS' })) { $f += 'RECOLHIMENTOS ANTECIPADOS' }
      # o OCR às vezes não lê o código no começo do campo (lê só "Crédito Fiscal • Antecipado"): a descrição completa também vale
      if (-not (NaLeitura $ls { param($t) (Tem $t 'RO020003') -or (Parece $t 'Crédito Fiscal - Antecipado') })) { $f += 'RO020003 - Crédito Fiscal - Antecipado' }
      return $f
    })
    if ($falta.Count) { throw ('Na aba Geral, não encontrei na tela: ' + ($falta -join ' · ')) }

    # aba Complementar (mais 2 Tabs: Cancelar → aba Geral; a seta troca de aba e o foco cai no Número Guia - DAR)
    Tab 2 400
    Confere; [RB]::Tecla($DIR, 900)
    $t = LerTela $script:dom.tela
    if (-not ((Parece $t 'Número Guia - DAR') -and (Parece $t 'Código de receita'))) { throw 'A aba Complementar não abriu.' }
    Dig $x.nr; Tab 2 400
    Dig '1658'; Start-Sleep -Milliseconds 400
    # 1 Tab (vai para a Data de vencimento, sem digitar): o cursor piscando em cima do último dígito faz o OCR ler "165"
    Tab 1 600
    Confere
    $falta = @(ConfereTela {
      param($ls)
      $f = @()
      foreach ($s in @($x.nr, '1658')) { if (-not (NaLeitura $ls { param($t) Tem $t $s })) { $f += $s } }
      return $f
    })
    if ($falta.Count) { throw ('Na aba Complementar, não encontrei na tela: ' + ($falta -join ' · ')) }

    if ($cfg.teste) {
      Descartar
      Ev @{ tipo = 'conferido'; i = $i; nr = $x.nr }
      $precisaNovo = $true
      break
    }

    Confere; [RB]::ComAlt(0x47, 2000)   # Alt+G = Gravar
    $t = LerTela $script:dom.tela
    # aviso "Código Duplicado — O seu cadastro será gravado com o código : N" (outro registro pegou o código): só tem OK
    if ((Parece $t 'Código Duplicado') -or (Parece $t 'será gravado com o código')) {
      Confere; [RB]::Tecla(0x0D, 2000)   # Enter = OK
      $t = LerTela $script:dom.tela
    }
    if ((Tem $t $x.nr) -or -not (Tem $t 'Cancelar')) {
      Start-Sleep -Milliseconds 1500
      $t = LerTela $script:dom.tela
    }
    if (Tem $t $x.nr) {
      $script:emEdicao = $false
      Ev @{ tipo = 'duvida'; i = $i; nr = $x.nr; parc = $x.parc }
      throw 'Depois do Gravar, a tela ainda mostra este DARE (o Domínio pode ter mostrado um aviso). Confira no Domínio se ele foi gravado.'
    }
    # gravou: o Domínio já abre o próximo registro em branco
    Ev @{ tipo = 'gravado'; i = $i; nr = $x.nr; parc = $x.parc }
  }
  Descartar
  Ev @{ tipo = 'fim'; n = $i }
} catch {
  $msg = [string]$_.Exception.Message
  if ($msg -like 'PAROU:*') {
    $msg = $msg.Substring(7).Trim()
    if ($script:emEdicao) { $msg += ' O registro que estava sendo digitado ficou aberto no Domínio: clique em Cancelar nele.' }
    $script:emEdicao = $false
  } else { Descartar }
  $img = GuardaErro $script:ultimaTela
  Ev @{ tipo = 'erro'; erro = $msg; i = $i; tela = $script:ultimaTela; imagem = $img }
  exit 1
} finally {
  Remove-Item -LiteralPath $script:tmp -ErrorAction SilentlyContinue
}
