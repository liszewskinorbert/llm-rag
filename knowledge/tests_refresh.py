from unittest.mock import patch
from . import tests_advanced_rag_v418 as local
from . import tests_routing_v4181 as cloud
from .models import QueryLog, AnswerCache

NEW = 'Nowa odpowiedź [1].'


class RefreshTests(local.AdvancedPipelineTests):
    def ask(self):
        return local.ask_with_diagnostics(self.user, local.QUESTION)

    @patch('knowledge.rag.embeddings', return_value=[[1, 0]])
    @patch('knowledge.rag.answer', side_effect=[local.GOOD, NEW])
    def test_regeneration_preserves_rating(self, generate, embed):
        _, _, original = self.ask()
        old = QueryLog.objects.get(pk=original['query_id'])
        old.feedback = 'good'
        old.save()
        AnswerCache.objects.all().delete()
        answer, sources, current = self.ask()
        self.assertEqual(answer, NEW)
        self.assertFalse(current['cache_hit'])
        self.assertNotEqual(current['query_id'], old.pk)
        old.refresh_from_db()
        self.assertEqual((old.answer, old.feedback), (local.GOOD, 'good'))
        row = QueryLog.objects.get(pk=current['query_id'])
        self.assertEqual((row.answer, row.sources, row.feedback), (NEW, sources, ''))
        answer, _, hit = self.ask()
        self.assertEqual(answer, NEW)
        self.assertTrue(hit['cache_hit'])
        self.assertEqual(hit['query_id'], row.pk)
        self.assertEqual(generate.call_count, 2)

    @patch('knowledge.rag.embeddings', return_value=[[1, 0]])
    @patch('knowledge.rag.answer', return_value=local.GOOD)
    def test_sources_changed_only(self, generate, embed):
        _, sources, first = self.ask()
        QueryLog.objects.filter(pk=first['query_id']).update(sources=[])
        _, returned, hit = self.ask()
        self.assertTrue(returned)
        self.assertEqual(returned, sources)
        self.assertEqual(QueryLog.objects.get(pk=hit['query_id']).sources, sources)
        generate.assert_called_once()


class RefreshCloudTests(cloud.RoutingTests):
    def test_cloud_cache_beats_stale_history(self):
        _, _, first = self.run_query(fresh=False)
        QueryLog.objects.filter(pk=first['query_id']).update(answer='Stara odpowiedź')
        answer, _, hit = self.run_query(fresh=False)
        self.assertTrue(hit['cache_hit'])
        self.assertEqual(answer, cloud.CLOUD)
        self.assertEqual(QueryLog.objects.get(pk=hit['query_id']).answer, answer)
        self.http.assert_called_once()
