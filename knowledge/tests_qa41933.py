from io import BytesIO
from importlib.util import find_spec
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from types import SimpleNamespace


class ReadableReport(SimpleTestCase):
    def setUp(self):
        self.rows = [dict(q='Co dalej?',answer='Raz [1].\nDwa.',error='',ok=True,elapsed=10,
                          model='local',terms='Raz',provider='ollama'),
                     dict(q='Drugie <script>',answer='',error='Timeout',ok=False,elapsed=3,
                          model='',terms='Nie pokazuj jako odpowiedzi')]
        self.run = SimpleNamespace(config={'mode':'Ollama'},rows=self.rows,cases=self.rows,
            state='done',pk=9,label='Próba',started=__import__('datetime').datetime.now())

    def render(self):
        return render_to_string('knowledge/_lab419.html',{'run419':self.run})

    def test_visible(self):
        html=self.render()
        self.assertEqual(html.count('<dt>Zadane Pytanie</dt>'),2)
        self.assertEqual(html.count('<dt>Ostateczna odpowiedź</dt>'),2)
        self.assertIn('Drugie &lt;script&gt;',html)
        self.assertIn('Nie uzyskano odpowiedzi.',html)
        self.assertIn('Timeout',html)
        self.assertEqual(html.count('Raz [1].'),1)
        self.assertLess(html.index('Raz [1].'), html.index('Wzorzec, źródła'))
        self.assertIn('id="case0"',html)
        self.assertIn('name="verdict"',html)

    def test_retrieval(self):
        self.run.config['mode']='Retrieval'
        html=self.render()
        self.assertEqual(html.count('Tryb wyszukiwania bez generowania odpowiedzi.'),2)
        self.assertNotIn('Raz [1].',html)

    def test_pdf(self):
        if not find_spec('reportlab'):
            self.skipTest('Opcjonalny ReportLab')
        from .lab419 import export_pdf
        from pypdf import PdfReader
        pdf=PdfReader(BytesIO(export_pdf(self.run).content))
        text=' '.join(page.extract_text() for page in pdf.pages)
        self.assertEqual(text.count('Zadane Pytanie'),2)
        self.assertEqual(text.count('Ostateczna odpowiedź'),2)
        self.assertIn('Raz [1].',text)

    def test_review_filters(self):
        self.rows[0]['human']='nie'
        html=self.render()
        self.assertIn('data-reviewed="nie"',html)
        self.assertIn('data-result="error"',html)
        self.assertIn('data-result="ok"',html)
        self.assertIn('data-kind="pending"',html)
        self.run.config['mode']='Retrieval'
        self.assertNotIn('data-kind="pending"',self.render())
