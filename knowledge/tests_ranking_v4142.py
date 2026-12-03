"""Regression tests for Django RAG v4.14.2. Run: python manage.py test knowledge.tests_ranking_v4142"""
from types import SimpleNamespace
from django.test import SimpleTestCase
from .ranking import rank_chunks, bm25_scores


def make_chunk(i, text, vector, filename='CV_Edyta_Drypa_RAG_uporzadkowany.txt'):
    return SimpleNamespace(
        pk=i + 1, position=i, document_id=2, text=text, vector=vector,
        section_title='', document=SimpleNamespace(filename=filename),
    )


class RankingV4142Tests(SimpleTestCase):
    def test_cv_filename_does_not_inflate_every_chunk_bm25(self):
        profile = make_chunk(0, 'OSOBA: Edyta Drypa. PROFIL ZAWODOWY. Specjalistka sprzedaży.', [1, 0])
        unrelated = make_chunk(1, 'Wykształcenie ekonomiczne. Prawo jazdy B.', [0, 1])
        scores = bm25_scores('Kim jest Edyta Drypa?', [profile, unrelated])
        self.assertGreater(scores[0], scores[1])
        self.assertEqual(scores[1], 0)

    def test_profile_question_uses_one_source_even_when_same_cv_has_five_chunks(self):
        fragments = [
            make_chunk(0, 'DOKUMENT: CV Edyty Drypy. OSOBA: Edyta Drypa. PROFIL ZAWODOWY. Specjalistka sprzedaży.', [.8, .6]),
            make_chunk(1, 'Kompetencje. Praca w sklepie i z towarem.', [.9, .4]),
            make_chunk(2, 'Zatrudnienie. Stanowiska w sklepach.', [.7, .7]),
            make_chunk(3, 'Obowiązki w Żabce. Praca z klientem.', [.6, .8]),
            make_chunk(4, 'Wykształcenie ekonomiczne. Angielski dobry.', [.5, .9]),
        ]
        selected = rank_chunks('Kim jest Edyta Drypa?', [.8, .6], fragments, top_k=5)
        self.assertEqual([x[2].pk for x in selected], [1])

    def test_exact_error_code_wins_over_nearby_code(self):
        correct = make_chunk(0, 'E133 oznacza brak sygnału.', [0, 1], filename='manual.txt')
        wrong = make_chunk(1, 'E134 oznacza błąd czujnika.', [1, 0], filename='manual.txt')
        selected = rank_chunks('Co oznacza E133?', [1, 0], [correct, wrong], top_k=5, min_similarity=.9)
        self.assertEqual([x[2].pk for x in selected], [1])

    def test_broad_question_can_keep_multiple_sources(self):
        a = make_chunk(0, 'Zatrudnienie w sklepie 2005–2010', [1, 0])
        b = make_chunk(1, 'Zatrudnienie w sklepie 2011–2020', [.95, .05])
        selected = rank_chunks('Wymień zatrudnienie w sklepach', [1, 0], [a, b], top_k=5, relative_cutoff=.2)
        self.assertEqual(len(selected), 2)
