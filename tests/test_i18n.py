import unittest

from dupgui.i18n import I18n


class TestI18n(unittest.TestCase):
    def test_english_translation(self):
        i18n = I18n("en")
        self.assertEqual(i18n.t("menu_settings"), "Settings")
        self.assertEqual(i18n.t("menu_export_report_json"), "Export JSON report…")
        self.assertEqual(i18n.t("dlg_export_json"), "Export JSON report")
        self.assertEqual(i18n.t("recoverable_part", size="1 KB"), " Recoverable space: 1 KB.")

    def test_spanish_translation(self):
        i18n = I18n("es")
        self.assertEqual(i18n.t("menu_settings"), "Configuración")

    def test_french_translation(self):
        i18n = I18n("fr")
        self.assertEqual(i18n.t("menu_settings"), "Paramètres")

    def test_chinese_translation(self):
        i18n = I18n("zh")
        self.assertEqual(i18n.t("menu_settings"), "设置")

    def test_fallback_for_unknown_key(self):
        i18n = I18n("en")
        self.assertEqual(i18n.t("this_key_does_not_exist"), "this_key_does_not_exist")


if __name__ == "__main__":
    unittest.main()
