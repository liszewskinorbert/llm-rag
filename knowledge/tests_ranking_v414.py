"""Run: python manage.py test knowledge.tests_ranking_v414"""
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, TestCase, override_settings
from django.contrib.auth import get_user_model
from .ranking import bm25_scores, rank_chunks, identifiers, RANKING_VERSION


def chunk(position, text, vector, filename='manual.txt', document_id=1):
    return SimpleNamespace(
        pk=position+1, document_id=document_id, position=position,
        text=text, vector=vector, section_title='',
        document=SimpleNamespace(filename=filename),
    )


class PureRankingTests(SimpleTestCase):
    def test_exact_code_beats_semantically_similar_different_code(self):
        right = chunk(0, 'Router XR-120: kod awarii E133 oznacza brak sygnału.', [0, 1])
        wrong = chunk(1, 'Router: kod E134 oznacza inny błąd.', [1, 0])
        ranked = rank_chunks('Co oznacza kod E133?', [1, 0], [right, wrong],
                             top_k=5, min_similarity=.9)
        self.assertEqual([x[2].pk for x in ranked], [right.pk])
        self.assertTrue(ranked[0][3]['exact_identifier'])

    def test_identifier_tokenization(self):
        self.assertIn('xr-120', identifiers('Router XR-120'))
        self.assertIn('e133', identifiers('Błąd E133'))
        self.assertNotIn('edyta', identifiers('Edyta Drypa'))

    def test_bm25_positive_for_correct_code(self):
        chunks = [chunk(0, 'Opis błędu E133', [0, 1]),
                  chunk(1, 'Opis umowy handlowej', [1, 0])]
        scores = bm25_scores('E133', chunks)
        self.assertGreater(scores[0], scores[1])

    def test_simple_name_question_uses_one_strong_source(self):
        weak = chunk(0, 'Wykształcenie ekonomiczne.', [1, 0])
        strong = chunk(1, 'Edyta Drypa to specjalistka sprzedaży.', [0.6, 0.8])
        ranked = rank_chunks('Kim jest Edyta Drypa?', [0.6, 0.8], [weak, strong], top_k=5)
        self.assertEqual([x[2].pk for x in ranked], [strong.pk])

    def test_multi_part_question_can_use_multiple_sources(self):
        a = chunk(0, 'Zatrudnienie: sklep 2007 do 2010.', [1, 0])
        b = chunk(1, 'Zatrudnienie: sklep 2011 do 2020.', [0.95, 0.05])
        ranked = rank_chunks('Wymień zatrudnienie w sklepach', [1, 0], [a, b],
                             top_k=5, relative_cutoff=.20)
        self.assertGreaterEqual(len(ranked), 2)

    def test_empty_input(self):
        self.assertEqual(rank_chunks('E133', [1, 0], []), [])

    def test_repeated_passages_are_deduplicated(self):
        a = chunk(0, 'Edyta Drypa prowadziła sklep i zajmowała się sprzedażą.', [1, 0])
        b = chunk(1, 'Edyta Drypa prowadziła sklep i zajmowała się sprzedażą.', [1, 0])
        ranked = rank_chunks('Kim jest Edyta Drypa?', [1, 0], [a, b], top_k=5)
        self.assertEqual(len(ranked), 1)


class CacheVersionTests(TestCase):
    def test_cache_key_includes_ranking_version(self):
        from .models import Document
        from .rag import _cache_key
        from .ai_providers import ai_scope
        user = get_user_model().objects.create_user('rank_cache_user', password='ValidPassword123!')
        with override_settings(OLLAMA_EMBED_MODEL='test-model'):
            with ai_scope(user):
                k1 = _cache_key(user, 'Pytanie testowe')
                with patch('knowledge.rag.RANKING_VERSION', 'changed-version'):
                    k2 = _cache_key(user, 'Pytanie testowe')
        self.assertNotEqual(k1, k2)
