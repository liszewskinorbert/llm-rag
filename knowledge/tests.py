from django.contrib.auth.models import Group
from .department_acl import scope_token
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from .models import Document, Chunk
from .rag import split_text, cosine, ask, lexical_score, ask_with_diagnostics

class ChunkingTests(TestCase):
    def test_empty_text(self):
        self.assertEqual(split_text(''), [])
    def test_short_text(self):
        self.assertEqual(split_text(' Ala ma kota '), ['Ala ma kota'])
    def test_long_text(self):
        result = split_text('Ala ma kota. ' * 500, size=100, overlap=20)
        self.assertGreater(len(result), 10)
        self.assertTrue(all(0 < len(x) <= 100 for x in result))
    def test_cosine(self):
        self.assertAlmostEqual(cosine([1, 0], [1, 0]), 1)
        self.assertEqual(cosine([1, 0], [0, 1]), 0)

def join_it(user):
    group, _ = Group.objects.get_or_create(name='IT')
    user.groups.add(group)
    return group


class IsolationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user('a', password='test123!xyz')
        self.b = User.objects.create_user('b', password='test123!xyz')
        self.doc = Document.objects.create(owner=self.a, department=join_it(self.a), filename='sekret.txt', file='documents/sekret.txt', status='ready', embedding_model='test-model', chunk_count=1)
        Chunk.objects.create(document=self.doc, position=0, text='Poufna informacja', vector=[1.0, 0.0])
    @override_settings(OLLAMA_EMBED_MODEL='test-model')
    @patch('knowledge.rag.embeddings', return_value=[[1.0, 0.0]])
    @patch('knowledge.rag.answer', return_value='Odpowiedź [1]')
    def test_owner_can_ask(self, mock_answer, mock_embed):
        result, sources = ask(self.a, 'Pytanie')
        self.assertEqual(len(sources), 1)
        self.assertEqual(result, 'Odpowiedź [1]')
    @override_settings(OLLAMA_EMBED_MODEL='test-model')
    @patch('knowledge.rag.embeddings')
    def test_other_user_cannot_access_chunks(self, mock_embed):
        result, sources = ask(self.b, 'Pytanie')
        self.assertEqual(sources, [])
        mock_embed.assert_not_called()
    def test_login_required(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)

class HybridTests(TestCase):
    def test_exact_identifiers(self):
        self.assertGreater(lexical_score('router XR-120', 'Awaria router XR-120.'), 0.9)
        self.assertEqual(lexical_score('XR-120', 'Niepowiązany tekst'), 0.0)

    def test_selection_by_keywords(self):
        User = get_user_model()
        user = User.objects.create_user('tester', password='test123!xyz')
        doc = Document.objects.create(owner=user, department=join_it(user), filename='x.txt', file='documents/x.txt', status='ready', embedding_model='test-model')
        Chunk.objects.create(document=doc, position=0, text='Numer urządzenia XR-120', vector=[0, 1])
        with override_settings(OLLAMA_EMBED_MODEL='test-model', RAG_MIN_SIMILARITY=0.9):
            with patch('knowledge.rag.embeddings', return_value=[[1, 0]]):
                with patch('knowledge.rag.answer', return_value='XR-120 [1]'):
                    response, sources, debug = ask_with_diagnostics(user, 'XR-120')
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['lexical_score'], 1.0)
        self.assertEqual(debug['selected_count'], 1)

    def test_download_is_private(self):
        User = get_user_model()
        owner = User.objects.create_user('first', password='test123!xyz')
        outsider = User.objects.create_user('second', password='test123!xyz')
        doc = Document.objects.create(owner=owner, department=join_it(owner), filename='x.txt', file='documents/x.txt', status='ready')
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(f'/document/{doc.pk}/').status_code, 404)

class BusinessFeatureTests(TestCase):
    def setUp(self):
        from .models import AnswerCache, QueryLog
        self.User = get_user_model()
        self.a = self.User.objects.create_user('test_a', password='SuperTest123!')
        self.b = self.User.objects.create_user('test_b', password='SuperTest123!')
        self.doc = Document.objects.create(owner=self.a, department=join_it(self.a), filename='doc.txt', file='documents/doc.txt', status='ready', embedding_model='test-model', index_revision=1)
        Chunk.objects.create(document=self.doc, position=0, text='Królik uprawia marchewkę.', vector=[1.0, 0.0])

    @override_settings(OLLAMA_EMBED_MODEL='test-model', OLLAMA_CHAT_MODEL='qwen2.5:1.5b')
    @patch('knowledge.rag.embeddings', return_value=[[1, 0]])
    @patch('knowledge.rag.answer', return_value='Królik uprawia marchewkę [1]')
    def test_cache_and_revision(self, mock_answer, mock_embed):
        from .models import QueryLog
        first, _, d1 = ask_with_diagnostics(self.a, 'Co uprawia Królik?')
        second, _, d2 = ask_with_diagnostics(self.a, 'Co uprawia Królik?')
        self.assertEqual(first, second)
        self.assertFalse(d1['cache_hit'])
        self.assertTrue(d2['cache_hit'])
        self.assertEqual(mock_answer.call_count, 1)
        self.assertEqual(QueryLog.objects.filter(owner=self.a).count(), 1)
        self.doc.index_revision += 1
        self.doc.save(update_fields=['index_revision'])
        _, _, d3 = ask_with_diagnostics(self.a, 'Co uprawia Królik?')
        self.assertFalse(d3['cache_hit'])
        self.assertEqual(mock_answer.call_count, 2)

    def test_stats_private_and_feedback_owner(self):
        from .models import QueryLog
        log = QueryLog.objects.create(owner=self.a, acl_scope=scope_token(self.a), question='Tajne', answer='Odpowiedz', model_name='test')
        self.client.force_login(self.b)
        self.assertNotContains(self.client.get('/stats/'), 'Tajne')
        self.assertEqual(self.client.post(f'/feedback/{log.pk}/', {'feedback': 'good'}).status_code, 404)
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(f'/feedback/{log.pk}/', {'feedback': 'good'}).status_code, 302)
        log.refresh_from_db()
        self.assertEqual(log.feedback, 'good')

    def test_folder_path_escape_rejected(self):
        from .models import FolderSource
        from .sync import resolve_folder
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            with override_settings(RAG_SYNC_ROOT=root):
                folder = FolderSource(owner=self.a, relative_path='../outside')
                with self.assertRaises(ValueError):
                    resolve_folder(folder)


class FeedbackAndSyncTests(TestCase):
    def setUp(self):
        from .models import QueryLog
        self.user = get_user_model().objects.create_user('owner_v31', password='ValidPassword123!')
        self.other = get_user_model().objects.create_user('other_v31', password='ValidPassword123!')
        self.entry = QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='Pytanie?', answer='Tak', model_name='test')

    def test_feedback_once_no_note_required(self):
        self.client.force_login(self.user)
        r = self.client.post(f'/feedback/{self.entry.pk}/', {'feedback': 'good'})
        self.assertEqual(r.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.feedback, 'good')
        self.assertEqual(self.entry.feedback_note, '')
        self.client.post(f'/feedback/{self.entry.pk}/', {'feedback': 'bad'})
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.feedback, 'good')
        self.assertNotContains(self.client.get('/history/'), 'Ocena zatwierdzona')
        self.assertContains(self.client.get('/history/?status=rated'), 'Ocena zatwierdzona')

    def test_feedback_cannot_be_changed_by_another_user(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(f'/feedback/{self.entry.pk}/', {'feedback': 'bad'}).status_code, 404)

    def test_sync_button_stages_local_txt_for_review(self):
        from .models import FolderSource, Document
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as root:
            self.user.is_superuser = True
            self.user.save()
            src = Path(root) / 'it' / 'instrukcje'
            src.mkdir(parents=True)
            (src / 'test.txt').write_text('Informacja do indeksowania.', encoding='utf-8')
            with TemporaryDirectory() as media:
                with override_settings(RAG_SYNC_ROOT=root, MEDIA_ROOT=media, OLLAMA_EMBED_MODEL='test-model'):
                    folder = FolderSource.objects.create(owner=self.user, department=join_it(self.user), relative_path='instrukcje')
                    self.client.force_login(self.user)
                    with patch('knowledge.rag.embeddings', return_value=[[0.1, 0.9]]):
                        response = self.client.post(f'/folders/{folder.pk}/sync/')
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(Document.objects.filter(source_folder=folder, status='review', department=folder.department).exists())
                    folder.refresh_from_db()
                    self.assertIsNotNone(folder.last_sync)

    def test_sync_button_admin_and_post_only(self):
        from .models import FolderSource
        folder = FolderSource.objects.create(owner=self.user, department=join_it(self.user), relative_path='instrukcje')
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(f'/folders/{folder.pk}/sync/').status_code, 403)
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(f'/folders/{folder.pk}/sync/').status_code, 405)


class StructuredIngestionTests(TestCase):
    def test_markdown_sections_preserve_titles(self):
        from .ingestion import _sections_from_markdown, chunk_section
        sections = _sections_from_markdown('# Konfiguracja\nSerwer A\n## Błędy\nKod XR-120 oznacza błąd.')
        self.assertEqual(len(sections), 2)
        self.assertEqual(sections[0].title, 'Konfiguracja')
        self.assertEqual(sections[1].title, 'Błędy')
        self.assertIn('XR-120', chunk_section(sections[1])[0])

    def test_docx_preserves_paragraph_table_order(self):
        from docx import Document as Word
        from .ingestion import prepare_document
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'source.docx'
            doc = Word()
            doc.add_heading('Serwis', level=1)
            doc.add_paragraph('Przed tabelą')
            table = doc.add_table(rows=2, cols=2)
            table.cell(0, 0).text = 'Kod'
            table.cell(0, 1).text = 'Opis'
            table.cell(1, 0).text = 'XR-120'
            table.cell(1, 1).text = 'Awaria'
            doc.add_paragraph('Po tabeli')
            doc.save(path)
            markdown, parts = prepare_document(path)
            self.assertLess(markdown.index('Przed tabelą'), markdown.index('XR-120'))
            self.assertLess(markdown.index('XR-120'), markdown.index('Po tabeli'))
            self.assertIn('| Kod | Opis |', markdown)
            self.assertEqual(parts[0][2], 'Serwis')

    def test_pdf_page_numbers(self):
        from unittest.mock import patch, MagicMock
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from .ingestion import extract_sections
        fake = MagicMock()
        first = MagicMock(); first.extract_text.return_value = 'Na pierwszej stronie.'
        second = MagicMock(); second.extract_text.return_value = 'Na drugiej stronie.'
        fake.pages = [first, second]
        with TemporaryDirectory() as root:
            file = Path(root) / 'sample.pdf'
            file.write_bytes(b'%PDF-1.4')
            with patch('knowledge.ingestion.PdfReader', return_value=fake):
                sections = extract_sections(file)
        self.assertEqual([s.page for s in sections], [1, 2])

    def test_queue_processes_pending_document(self):
        from tempfile import TemporaryDirectory
        from django.core.files.base import ContentFile
        from django.core.management import call_command
        from django.test import override_settings
        from django.contrib.auth import get_user_model
        from .models import Document
        from io import StringIO
        with TemporaryDirectory() as media:
            with override_settings(MEDIA_ROOT=media, OLLAMA_EMBED_MODEL='test-model'):
                owner = get_user_model().objects.create_user('v4_owner', password='testPassword123!')
                doc = Document.objects.create(owner=owner, department=join_it(owner), filename='instrukcja.txt', status='pending')
                doc.file.save('instrukcja.txt', ContentFile('Przycisk XR-120 jest czerwony.'.encode('utf-8')))
                from .knowledge_review import digest, file_hash
                from .models import KnowledgeReview
                text = 'Przycisk XR-120 jest czerwony.'
                h = digest(text)
                KnowledgeReview.objects.create(document=doc, source_hash=file_hash(doc),
                    original=text, draft=text, approved_hash=h, validated_hash=h,
                    report={'draft_hash': h, 'missing': [], 'comparisons': []})
                with patch('knowledge.rag.embeddings', return_value=[[0.2, 0.8]]):
                    call_command('process_rag_queue', limit=1, stdout=StringIO())
                doc.refresh_from_db()
                self.assertEqual(doc.status, 'ready')
                self.assertTrue(doc.normalized_text)
                self.assertEqual(doc.parser_version, 4)
                self.assertEqual(doc.chunks.count(), 1)

    def test_normalized_preview_owner_only(self):
        from django.contrib.auth import get_user_model
        from .models import Document
        u = get_user_model().objects.create_user('v4_u', password='testPassword123!')
        other = get_user_model().objects.create_user('v4_other', password='testPassword123!')
        doc = Document.objects.create(owner=u, department=join_it(u), filename='t.txt', file='documents/t.txt', status='ready', normalized_text='# Treść')
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/document/{doc.pk}/markdown/').status_code, 404)
        self.client.force_login(u)
        response = self.client.get(f'/document/{doc.pk}/markdown/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Treść', response.content.decode('utf-8'))


class ArchiveAndDedupTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('archive_owner', password='TestPassword123!')
        self.client.force_login(self.user)

    def test_stats_hides_history_and_archive_shows_it(self):
        from .models import QueryLog
        QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='Tajne pytanie?', answer='Odpowiedz', model_name='test')
        self.assertNotContains(self.client.get('/stats/'), 'Tajne pytanie?')
        self.assertContains(self.client.get('/history/'), 'Tajne pytanie?')

    def test_archive_collapses_old_duplicate_questions(self):
        from .models import QueryLog
        QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='Jaki kod?', answer='Stara odpowiedź', model_name='test')
        QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), question='  JAKI   kod? ', answer='Nowa odpowiedź', model_name='test')
        response = self.client.get('/history/')
        self.assertEqual(len(response.context['queries']), 1)

    def test_request_key_unique_per_user(self):
        from django.db import IntegrityError, transaction
        from .models import QueryLog
        QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), request_key='a'*64, question='A', model_name='test')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueryLog.objects.create(owner=self.user, acl_scope=scope_token(self.user), request_key='a'*64, question='A', model_name='test')


class RankingAndQualityTests(TestCase):
    def setUp(self):
        from .models import EvaluationCase
        from site_controls.models import SiteDisplay
        SiteDisplay.objects.filter(pk=1).update(quality_lab=True)
        self.owner = get_user_model().objects.create_superuser('quality_owner', password='Password123!', is_staff=True)
        self.other = get_user_model().objects.create_user('quality_other', password='Password123!')
        self.doc = Document.objects.create(owner=self.owner, department=join_it(self.owner), filename='manual.txt', file='documents/manual.txt',status='ready',embedding_model='test-model')
        self.a = Chunk.objects.create(document=self.doc, position=0, text='Router XR-120 ma kod awarii E01.', vector=[0.6,0.8])
        self.b = Chunk.objects.create(document=self.doc, position=1, text='Rośliny zielone kwitną wiosną.', vector=[1.0,0.0])

    def test_bm25_and_identifier_ranking(self):
        from .ranking import bm25_scores, rank_chunks
        docs=[self.a,self.b]
        vals=bm25_scores('XR-120 E01',docs)
        self.assertGreater(vals[0],vals[1])
        ranked=rank_chunks('XR-120 E01',[1.0,0.0],docs,top_k=1,candidate_limit=2,min_similarity=0.9)
        self.assertEqual(ranked[0][2].pk,self.a.pk)
        self.assertTrue(ranked[0][3]['exact_identifier'])

    def test_no_candidates(self):
        from .ranking import rank_chunks
        self.assertEqual(rank_chunks('XYZ-999',[1.,0.],[],top_k=3),[])

    def test_admin_permissions(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get('/quality/').status_code,404)
        self.assertEqual(self.client.post('/quality/add/',{'question':'test','expected_terms':'x'}).status_code,404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get('/quality/').status_code,200)
        self.client.post('/quality/add/',{'question':'Jaki jest kod?','expected_terms':'E01; XR-120','expected_document':str(self.doc.pk)})
        from .models import EvaluationCase
        self.assertEqual(EvaluationCase.objects.filter(owner=self.owner).count(),1)

    def test_case_cannot_reference_other_users_documents(self):
        foreign = Document.objects.create(owner=self.other, filename='foreign.txt',file='documents/foreign.txt',status='ready')
        self.client.force_login(self.owner)
        self.client.post('/quality/add/',{'question':'Pytanie','expected_terms':'test','expected_document':str(foreign.pk)})
        from .models import EvaluationCase
        self.assertFalse(EvaluationCase.objects.filter(owner=self.owner).exists())

    @patch('knowledge.evaluation.ask_with_diagnostics')
    def test_evaluation_saves_result(self,mock_ask):
        from .evaluation import evaluate_case
        from .models import EvaluationCase
        case = EvaluationCase.objects.create(owner=self.owner, question='Kod?',expected_terms='XR-120; E01', expected_document=self.doc)
        mock_ask.return_value = ('Awaria XR-120 kod E01', [{'document_id':self.doc.pk}], {'model':'test'})
        result = evaluate_case(case)
        self.assertTrue(result.terms_passed)
        self.assertTrue(result.source_passed)
        self.assertTrue(result.run_id)

    @override_settings(OLLAMA_EMBED_MODEL='test-model',OLLAMA_CHAT_MODEL='qwen2.5:1.5b')
    @patch('knowledge.rag.embeddings', return_value=[[0.6,0.8]])
    @patch('knowledge.rag.answer',return_value='Router XR-120 [1]')
    def test_ranked_sources_and_cache(self,mock_answer,mock_embed):
        # Od v4.12 administrator korzysta z chronionej lokalnej Ollama tylko
        # wtedy, gdy jest jej właścicielem. Test izolujemy od wspólnej chmury.
        from .models import AIConfiguration
        AIConfiguration.objects.create(
            pk=1, owner=self.owner, owner_uses_local=True,
            is_active=True, ollama_chat_model='qwen2.5:1.5b',
            ollama_embed_model='test-model',
        )
        first,sources,diag=ask_with_diagnostics(self.owner,'XR-120')
        self.assertIn('bm25',sources[0])
        self.assertIn('ranking_score',sources[0])
        second,_,d2=ask_with_diagnostics(self.owner,'XR-120')
        self.assertEqual(first,second)
        self.assertTrue(d2['cache_hit'])
        self.assertEqual(mock_answer.call_count,1)
