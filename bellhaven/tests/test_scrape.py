import unittest
from unittest.mock import patch
from bellhaven.scrape import _Page, _detail, _locations, ScrapeError

class ScrapeTests(unittest.TestCase):
    def test_extract_preserves_multiple_care_labels_and_zip(self):
        fixture = _Page('<h1>Example Community</h1><dl><dt>Address</dt>'
                        '<dd>50 River Rd<br>Example, MA 01234</dd>'
                        '<dt>Care offerings</dt><dd><span class="badge">Assisted Living</span>'
                        '<span class="badge">Memory Support</span></dd></dl>')
        with patch('bellhaven.scrape._fetch', return_value=fixture):
            row = _detail('https://example.com/communities/example')
        self.assertEqual(row['zip'],'01234')
        self.assertEqual(row['street'],'50 River Rd')
        self.assertEqual(row['care'],['Assisted Living','Memory Support'])

    def test_missing_essential_field_fails_closed(self):
        fixture = _Page('<h1>Example Community</h1><dl><dt>Address</dt>'
                        '<dd>50 River Rd<br>Example, MA 01234</dd></dl>')
        with patch('bellhaven.scrape._fetch', return_value=fixture), self.assertRaises(ScrapeError):
            _detail('https://example.com/communities/example')

    def test_only_same_origin_facility_urls(self):
        fixture = _Page('<a href="/communities/one?q=2"></a><a href="/communities/one/"></a>'
                        '<a href="https://outside.example/communities/two"></a>'
                        '<a href="/communities?page=2"></a>')
        self.assertEqual(_locations(fixture,'https://main.example/communities'),
                         {'https://main.example/communities/one'})
