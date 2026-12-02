"""Hito «hallazgos» C: el filtro del mensaje del modelo (mensaje_seguro) frena montos y ligas; solo el código los
pone al llenar {monto} y {liga}."""

import unittest

from _base import PeyFalso  # noqa: F401 — agrega aws/ al path
from inscrito.ia import adopcion as ad


class PruebasFiltroMensaje(unittest.TestCase):
    PERMITIDOS = ("monto", "liga", "colegio")

    def test_las_tres_frases_de_la_revision_se_frenan(self):
        for m in ("Entra a bit.ly/x y aparta con 150", "Paga 4850 hoy y listo", "Son ＄150 de prueba"):
            self.assertIsNone(ad.mensaje_seguro(m, self.PERMITIDOS), m)

    def test_numeros_de_dos_o_mas_digitos_y_digitos_de_ancho_completo_se_frenan(self):
        for m in ("Aparta con 15 hoy.", "Son 4 850.", "Son 1,500.", "Aparta con １５ hoy.", "Paso 12: acepta."):
            self.assertIsNone(ad.mensaje_seguro(m, self.PERMITIDOS), m)

    def test_dominios_con_cualquier_tld_y_rutas_se_frenan(self):
        for m in ("Entra a pago.xyz", "Ve a inscrito.lat ahora", "Abre ｂａｎｏｒｔｅ．ｃｏｍ", "Toca /codi en tu app",
                  "Busca codi/activar", "Ya está en tu app.Luego toca Activar"):
            self.assertIsNone(ad.mensaje_seguro(m, self.PERMITIDOS), m)

    def test_punto_final_de_frase_paso_de_un_digito_y_marcadores_permitidos_pasan(self):
        for m in ("Ábrelo en tu app. Luego toca Activar.", "Paso 2: toca Activar y listo.",
                  "Primero abre tu banco; luego busca CoDi.", "Aparta tu lugar con {monto} aquí: {liga}.",
                  "Listo, en {colegio} te esperamos. Acepta el cobro de {monto}. Guía: {liga}"):
            self.assertEqual(ad.mensaje_seguro(m, self.PERMITIDOS), m, m)


if __name__ == "__main__":
    unittest.main()
