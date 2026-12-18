import json
from html.parser import HTMLParser
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from PyQt5.QtCore import QUrl

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/my_package'))
from html_json import script_json


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.count=0
    def handle_starttag(self,tag,attrs):
        if tag=='script':
            self.count+=1


class HtmlSecurityTest(unittest.TestCase):
    def test_point_text_cannot_escape_an_inline_script_in_map_or_editor(self):
        payload={'name':'</script><script>window.AUDIT_INJECTED=true</script>','comments':'<&>\u2028\u2029'}
        encoded=script_json(payload)
        self.assertEqual(json.loads(encoded),payload)
        parsed=Scripts()
        parsed.feed('<script>window.data='+encoded+';</script>')
        self.assertEqual(parsed.count,1)
        self.assertNotIn('<',encoded)

    def test_external_pages_and_untrusted_files_cannot_replace_the_embedded_app(self):
        from local_web_page import LocalWebPage
        from PyQt5.QtWebEngineWidgets import QWebEnginePage
        with patch('local_web_page.QDesktopServices.openUrl') as external:
            self.assertFalse(LocalWebPage.acceptNavigationRequest(None,QUrl('https://example.test/'),QWebEnginePage.NavigationTypeOther,True))
            external.assert_not_called()
            self.assertFalse(LocalWebPage.acceptNavigationRequest(None,QUrl('https://example.test/'),QWebEnginePage.NavigationTypeLinkClicked,True))
            external.assert_called_once()
            self.assertFalse(LocalWebPage.acceptNavigationRequest(None,QUrl('file:///C:/Windows/system.ini'),QWebEnginePage.NavigationTypeOther,True))

if __name__=='__main__':
    unittest.main()
