"""Dibuja un QR como SVG escalable (port de `src/qr.ts`).

El Worker usa la biblioteca `qrcode-generator` de Kazuhiko Arase (licencia MIT). Aquí está portado el
mismo algoritmo, recortado a lo que usa Inscrito (modo byte, corrección M, versión automática), para que
la Lambda siga sin dependencias y el SVG salga idéntico al del Worker (las pruebas lo comparan módulo a
módulo con la biblioteca original cuando hay Node).
"""

from __future__ import annotations

# Bloques Reed-Solomon de la corrección M, versiones 1 a 40: (cuántos, total, datos)…
_RS_M = (
    (1, 26, 16), (1, 44, 28), (1, 70, 44), (2, 50, 32), (2, 67, 43), (4, 43, 27), (4, 49, 31),
    (2, 60, 38, 2, 61, 39), (3, 58, 36, 2, 59, 37), (4, 69, 43, 1, 70, 44), (1, 80, 50, 4, 81, 51),
    (6, 58, 36, 2, 59, 37), (8, 59, 37, 1, 60, 38), (4, 64, 40, 5, 65, 41), (5, 65, 41, 5, 66, 42),
    (7, 73, 45, 3, 74, 46), (10, 74, 46, 1, 75, 47), (9, 69, 43, 4, 70, 44), (3, 70, 44, 11, 71, 45),
    (3, 67, 41, 13, 68, 42), (17, 68, 42), (17, 74, 46), (4, 75, 47, 14, 76, 48), (6, 73, 45, 14, 74, 46),
    (8, 75, 47, 13, 76, 48), (19, 74, 46, 4, 75, 47), (22, 73, 45, 3, 74, 46), (3, 73, 45, 23, 74, 46),
    (21, 73, 45, 7, 74, 46), (19, 75, 47, 10, 76, 48), (2, 74, 46, 29, 75, 47), (10, 74, 46, 23, 75, 47),
    (14, 74, 46, 21, 75, 47), (14, 74, 46, 23, 75, 47), (12, 75, 47, 26, 76, 48), (6, 75, 47, 34, 76, 48),
    (29, 74, 46, 14, 75, 47), (13, 74, 46, 32, 75, 47), (40, 75, 47, 7, 76, 48), (18, 75, 47, 31, 76, 48),
)

_POSICIONES = (
    (), (6, 18), (6, 22), (6, 26), (6, 30), (6, 34), (6, 22, 38), (6, 24, 42), (6, 26, 46), (6, 28, 50),
    (6, 30, 54), (6, 32, 58), (6, 34, 62), (6, 26, 46, 66), (6, 26, 48, 70), (6, 26, 50, 74), (6, 30, 54, 78),
    (6, 30, 56, 82), (6, 30, 58, 86), (6, 34, 62, 90), (6, 28, 50, 72, 94), (6, 26, 50, 74, 98),
    (6, 30, 54, 78, 102), (6, 28, 54, 80, 106), (6, 32, 58, 84, 110), (6, 30, 58, 86, 114),
    (6, 34, 62, 90, 118), (6, 26, 50, 74, 98, 122), (6, 30, 54, 78, 102, 126), (6, 26, 52, 78, 104, 130),
    (6, 30, 56, 82, 108, 134), (6, 34, 60, 86, 112, 138), (6, 30, 58, 86, 114, 142), (6, 34, 62, 90, 118, 146),
    (6, 30, 54, 78, 102, 126, 150), (6, 24, 50, 76, 102, 128, 154), (6, 28, 54, 80, 106, 132, 158),
    (6, 32, 58, 84, 110, 136, 162), (6, 26, 54, 82, 110, 138, 166), (6, 30, 58, 86, 114, 142, 170),
)

_NIVEL_M = 0
_MODO_BYTE = 4
_G15 = 0b10100110111
_G18 = 0b1111100100101
_G15_MASK = 0b101010000010010

_EXP = [0] * 256
_LOG = [0] * 256
for _i in range(8):
    _EXP[_i] = 1 << _i
for _i in range(8, 256):
    _EXP[_i] = _EXP[_i - 4] ^ _EXP[_i - 5] ^ _EXP[_i - 6] ^ _EXP[_i - 8]
for _i in range(255):
    _LOG[_EXP[_i]] = _i


def _gexp(n: int) -> int:
    return _EXP[n % 255]


def _bloques(version: int) -> list[tuple[int, int]]:
    fila, bloques = _RS_M[version - 1], []
    for i in range(0, len(fila), 3):
        bloques += [(fila[i + 1], fila[i + 2])] * fila[i]
    return bloques


def _digitos_bch(d: int) -> int:
    return d.bit_length()


def _bch_tipo(dato: int) -> int:
    d = dato << 10
    while _digitos_bch(d) - _digitos_bch(_G15) >= 0:
        d ^= _G15 << (_digitos_bch(d) - _digitos_bch(_G15))
    return ((dato << 10) | d) ^ _G15_MASK


def _bch_version(dato: int) -> int:
    d = dato << 12
    while _digitos_bch(d) - _digitos_bch(_G18) >= 0:
        d ^= _G18 << (_digitos_bch(d) - _digitos_bch(_G18))
    return (dato << 12) | d


_MASCARAS = (
    lambda i, j: (i + j) % 2 == 0,
    lambda i, j: i % 2 == 0,
    lambda i, j: j % 3 == 0,
    lambda i, j: (i + j) % 3 == 0,
    lambda i, j: (i // 2 + j // 3) % 2 == 0,
    lambda i, j: (i * j) % 2 + (i * j) % 3 == 0,
    lambda i, j: ((i * j) % 2 + (i * j) % 3) % 2 == 0,
    lambda i, j: ((i * j) % 3 + (i + j) % 2) % 2 == 0,
)


def _polinomio_ec(n: int) -> list[int]:
    p = [1]
    for i in range(n):
        q = [0] * (len(p) + 1)
        for a, x in enumerate(p):
            for b, y in enumerate((1, _gexp(i))):
                q[a + b] ^= _gexp(_LOG[x] + _LOG[y])
        p = q
    return p


def _residuo(datos: list[int], gen: list[int]) -> list[int]:
    num = datos + [0] * (len(gen) - 1)
    for i in range(len(datos)):
        if num[i]:
            factor = _LOG[num[i]]
            for k, g in enumerate(gen):
                num[i + k] ^= _gexp(_LOG[g] + factor)
    return num[len(datos):]


def _largo_conteo(version: int) -> int:
    return 8 if version < 10 else 16


def _bytes(texto: str) -> list[int]:
    # Igual que `qrcode.stringToBytes` por defecto: cada unidad UTF-16 & 0xff (qrString es ASCII).
    unidades = texto.encode("utf-16-le")
    return [unidades[i] for i in range(0, len(unidades), 2)]


def _codewords(datos: list[int], version: int) -> list[int]:
    bloques = _bloques(version)
    total_datos = sum(d for _, d in bloques)
    bits: list[int] = []

    def poner(n: int, largo: int) -> None:
        bits.extend((n >> (largo - i - 1)) & 1 for i in range(largo))

    poner(_MODO_BYTE, 4)
    poner(len(datos), _largo_conteo(version))
    for b in datos:
        poner(b, 8)
    if len(bits) > total_datos * 8:
        raise ValueError("El texto no cabe en un QR")
    if len(bits) + 4 <= total_datos * 8:
        poner(0, 4)
    while len(bits) % 8:
        bits.append(0)
    relleno = (0xEC, 0x11)
    i = 0
    while len(bits) < total_datos * 8:
        poner(relleno[i % 2], 8)
        i += 1
    buffer = [int("".join(map(str, bits[k:k + 8])), 2) for k in range(0, len(bits), 8)]

    dc, ec, inicio = [], [], 0
    for total, dato in bloques:
        bloque = buffer[inicio:inicio + dato]
        inicio += dato
        dc.append(bloque)
        ec.append(_residuo(bloque, _polinomio_ec(total - dato)))
    salida = []
    for i in range(max(len(b) for b in dc)):
        salida += [b[i] for b in dc if i < len(b)]
    for i in range(max(len(b) for b in ec)):
        salida += [b[i] for b in ec if i < len(b)]
    return salida


class _Matriz:
    def __init__(self, version: int, codewords: list[int], prueba: bool, mascara: int):
        n = self.n = version * 4 + 17
        self.m: list[list[bool | None]] = [[None] * n for _ in range(n)]
        for fila, col in ((0, 0), (n - 7, 0), (0, n - 7)):
            self._buscador(fila, col)
        self._alineacion(version)
        for i in range(8, n - 8):
            if self.m[i][6] is None:
                self.m[i][6] = i % 2 == 0
            if self.m[6][i] is None:
                self.m[6][i] = i % 2 == 0
        self._info_tipo(prueba, mascara)
        if version >= 7:
            self._info_version(version, prueba)
        self._datos(codewords, mascara)

    def _buscador(self, fila: int, col: int) -> None:
        for r in range(-1, 8):
            if not 0 <= fila + r < self.n:
                continue
            for c in range(-1, 8):
                if not 0 <= col + c < self.n:
                    continue
                self.m[fila + r][col + c] = ((0 <= r <= 6 and c in (0, 6)) or (0 <= c <= 6 and r in (0, 6))
                                             or (2 <= r <= 4 and 2 <= c <= 4))

    def _alineacion(self, version: int) -> None:
        pos = _POSICIONES[version - 1]
        for fila in pos:
            for col in pos:
                if self.m[fila][col] is not None:
                    continue
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        self.m[fila + r][col + c] = r in (-2, 2) or c in (-2, 2) or (r == 0 and c == 0)

    def _info_version(self, version: int, prueba: bool) -> None:
        bits = _bch_version(version)
        for i in range(18):
            mod = not prueba and (bits >> i) & 1 == 1
            self.m[i // 3][i % 3 + self.n - 11] = mod
            self.m[i % 3 + self.n - 11][i // 3] = mod

    def _info_tipo(self, prueba: bool, mascara: int) -> None:
        bits = _bch_tipo((_NIVEL_M << 3) | mascara)
        n = self.n
        for i in range(15):
            mod = not prueba and (bits >> i) & 1 == 1
            if i < 6:
                self.m[i][8] = mod
            elif i < 8:
                self.m[i + 1][8] = mod
            else:
                self.m[n - 15 + i][8] = mod
        for i in range(15):
            mod = not prueba and (bits >> i) & 1 == 1
            if i < 8:
                self.m[8][n - i - 1] = mod
            elif i < 9:
                self.m[8][15 - i] = mod
            else:
                self.m[8][15 - i - 1] = mod
        self.m[n - 8][8] = not prueba

    def _datos(self, datos: list[int], mascara: int) -> None:
        mask = _MASCARAS[mascara]
        inc, fila, bit, byte = -1, self.n - 1, 7, 0
        col = self.n - 1
        while col > 0:
            if col == 6:
                col -= 1
            while True:
                for c in range(2):
                    if self.m[fila][col - c] is None:
                        oscuro = byte < len(datos) and (datos[byte] >> bit) & 1 == 1
                        if mask(fila, col - c):
                            oscuro = not oscuro
                        self.m[fila][col - c] = oscuro
                        bit -= 1
                        if bit == -1:
                            byte += 1
                            bit = 7
                fila += inc
                if fila < 0 or fila >= self.n:
                    fila -= inc
                    inc = -inc
                    break
            col -= 2

    def penalizacion(self) -> float:
        m, n, puntos = self.m, self.n, 0.0
        for r in range(n):
            for c in range(n):
                iguales = sum(1 for dr in (-1, 0, 1) for dc in (-1, 0, 1)
                              if (dr or dc) and 0 <= r + dr < n and 0 <= c + dc < n and m[r + dr][c + dc] == m[r][c])
                if iguales > 5:
                    puntos += 3 + iguales - 5
        for r in range(n - 1):
            for c in range(n - 1):
                k = m[r][c] + m[r + 1][c] + m[r][c + 1] + m[r + 1][c + 1]
                if k in (0, 4):
                    puntos += 3
        patron = (True, False, True, True, True, False, True)
        for r in range(n):
            for c in range(n - 6):
                if tuple(m[r][c:c + 7]) == patron:
                    puntos += 40
        for c in range(n):
            columna = [m[r][c] for r in range(n)]
            for r in range(n - 6):
                if tuple(columna[r:r + 7]) == patron:
                    puntos += 40
        oscuros = sum(sum(1 for x in fila if x) for fila in m)
        return puntos + abs(100 * oscuros / n / n - 50) / 5 * 10


def matriz_qr(texto: str) -> list[list[bool]]:
    """Módulos del QR (True = oscuro), corrección M, versión mínima que alcance."""
    datos = _bytes(texto)
    version = 1
    while version < 40:
        bits = 4 + _largo_conteo(version) + 8 * len(datos)
        if bits <= sum(d for _, d in _bloques(version)) * 8:
            break
        version += 1
    codewords = _codewords(datos, version)
    mejor, menor = 0, 0.0
    for mascara in range(8):
        p = _Matriz(version, codewords, True, mascara).penalizacion()
        if mascara == 0 or p < menor:
            mejor, menor = mascara, p
    return [[bool(x) for x in fila] for fila in _Matriz(version, codewords, False, mejor).m]


def qr_svg(texto: str) -> str:
    """Igual que `qrcode(0, "M").createSvgTag({cellSize: 4, margin: 2, scalable: true})`."""
    m = matriz_qr(texto)
    celda, margen = 4, 2
    tam = len(m) * celda + margen * 2
    rect = f"l{celda},0 0,{celda} -{celda},0 0,-{celda}z "
    trazo = "".join(f"M{c * celda + margen},{r * celda + margen}{rect}"
                    for r, fila in enumerate(m) for c, oscuro in enumerate(fila) if oscuro)
    return (f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {tam} {tam}" '
            f' preserveAspectRatio="xMinYMin meet"><rect width="100%" height="100%" fill="white" cx="0" cy="0"/>'
            f'<path d="{trazo}" stroke="transparent" fill="black"/></svg>')
