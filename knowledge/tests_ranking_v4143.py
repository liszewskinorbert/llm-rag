"""Regression tests for Django RAG v4.14.3.

Run: python manage.py test knowledge.tests_ranking_v4143
"""
from types import SimpleNamespace
from django.test import SimpleTestCase
from .ranking import rank_chunks


def chunk(pk, text, vector, filename, doc_id, position=0, section=''):
    return SimpleNamespace(
        pk=pk, text=text, vector=vector, position=position,
        section_title=section, document_id=doc_id,
        document=SimpleNamespace(filename=filename),
    )


class SubjectAndSectionTests(SimpleTestCase):
    def setUp(self):
        self.profile = chunk(1, 'OSOBA: Edyta Drypa. PROFIL ZAWODOWY. Specjalistka sprzedaży.',
                             [1.0, 0.0], 'CV_Edyta_Drypa_RAG_uporzadkowany.txt', 2)
        self.education = chunk(2, '5. WYKSZTAŁCENIE. Magister ekonomii, Wyższa Szkoła Umiejętności. '
                                'Licencjat z ekonomii. Liceum ogólnokształcące.',
                               [.4, .9], 'CV_Edyta_Drypa_RAG_uporzadkowany.txt', 2, position=4)
        self.helpdesk = chunk(3, 'PYTANIA TESTOWE. Jakie wykształcenie ma pracownik? '
                               'Pracownik helpdesk obsługuje konto i zgłoszenia.',
                              [1.0, 0.0], 'HelpDesk_10_procedur_zgloszen_RAG.txt', 4)
        self.hr = chunk(4, 'Procedura HR. Kandydat musi wykazać wykształcenie.',
                        [.95, .05], 'HR_10_procedur_kadrowych_RAG.txt', 5)

    def test_education_uses_relevant_cv_section_only(self):
        ranked = rank_chunks('Jakie wykształcenie ma Edyta Drypa?', [1.0, 0.0],
                             [self.profile, self.helpdesk, self.education, self.hr],
                             top_k=5)
        self.assertEqual([x[2].pk for x in ranked], [self.education.pk])

    def test_polish_inflection_of_person_name(self):
        ranked = rank_chunks('Porównaj wykształcenie Edyty Drypy i Anny Kowalskiej', [1., 0.],
                             [self.profile, self.education,
                              chunk(5, 'WYKSZTAŁCENIE. Anna Kowalska ukończyła studia informatyczne.',
                                    [.2, .98], 'CV_Anna_Kowalska.txt', 6), self.hr],
                             top_k=5)
        ids = [row[2].document_id for row in ranked]
        self.assertEqual(set(ids), {2, 6})
        self.assertEqual(len(ids), len(set(ids)) if len(ids) == 2 else len(ids))
        self.assertNotIn(5, ids)

    def test_comparison_preserves_both_cv_documents(self):
        other = chunk(5, 'WYKSZTAŁCENIE. Anna Kowalska ukończyła studia informatyczne.',
                      [.2, .98], 'CV_Anna_Kowalska.txt', 6)
        selected = rank_chunks('Porównaj wykształcenie Edyta Drypa i Anna Kowalska',
                               [1, 0], [self.profile, self.education, self.helpdesk, other], top_k=2)
        self.assertEqual({r[2].document_id for r in selected}, {2, 6})
        self.assertNotIn(3, [r[2].pk for r in selected])

    def test_generic_question_not_limited_to_cv(self):
        selected = rank_chunks('Jak sprawdzić wykształcenie kandydata?', [1, 0],
                               [self.education, self.helpdesk], top_k=2, relative_cutoff=.1)
        self.assertGreaterEqual(len(selected), 1)
        self.assertIn(self.helpdesk.pk, [r[2].pk for r in selected])

    def test_exact_error_code_still_excludes_conflicting_code(self):
        right = chunk(10, 'Kod E133: utrata sygnału.', [0, 1], 'router.txt', 10)
        wrong = chunk(11, 'Kod E134: błąd czujnika.', [1, 0], 'router.txt', 10)
        selected = rank_chunks('Co oznacza E133?', [1, 0], [wrong, right], top_k=5, min_similarity=.9)
        self.assertEqual([r[2].pk for r in selected], [right.pk])

    def test_who_is_question_retains_one_profile(self):
        selected = rank_chunks('Kim jest Edyta Drypa?', [1, 0],
                               [self.profile, self.education, self.helpdesk], top_k=5)
        self.assertEqual([r[2].pk for r in selected], [self.profile.pk])
