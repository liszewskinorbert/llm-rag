import importlib.util
import unittest
from types import SimpleNamespace
from pathlib import Path

spec = importlib.util.spec_from_file_location('ranking', Path(__file__).with_name('ranking_v4_14_4.py'))
ranking = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ranking)


def make_chunks(doc_id=2, name='Edyta_Drypa', n=6):
    sections = [
        'CV OSOBA: Edyta Drypa. 2. PROFIL ZAWODOWY. 3. KLUCZOWE KOMPETENCJE.',
        '4. DOŚWIADCZENIE ZAWODOWE 4.1. Pracodawca: Żabka. Okres: 2025.',
        '4.3. Pracodawca: Dino. Okres: 2020. 4.5. Pracodawca: Arpol.',
        '4.8. Pracodawca: Żabka. Okres: 2014. 4.10. Pracodawca: Straż Miejska.',
        '4.12. Pracodawca: Zakład Ogólnobudowlany. 5. WYKSZTAŁCENIE: Magister ekonomii. Licencjat.',
        '7. ZASADY INTERPRETACJI DOKUMENTU: nie należy dopowiadać.',
    ]
    return [SimpleNamespace(document=SimpleNamespace(filename=f'CV_{name}_RAG.txt'), document_id=doc_id,
                            text=t, section_title='', position=i+1, vector=[1.0, 0.0]) for i,t in enumerate(sections[:n])]


class Tests(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(ranking._scope('Jakie wykształcenie ma Edyta Drypa?'), 'simple')
        self.assertEqual(ranking._scope('Podaj pełną historię zatrudnienia Edyty Drypy'), 'broad')
        self.assertEqual(ranking._scope('Znajdź wszystkie dokumenty dotyczące Edyty Drypy i przygotuj zbiorcze podsumowanie jej wykształcenia, doświadczenia zawodowego i umiejętności'), 'broad')
        self.assertEqual(ranking._scope('Porównaj wykształcenie Edyty Drypy i Anny Kowalskiej'), 'comparison')

    def test_broad_full_cv(self):
        chunks = make_chunks()
        selected = ranking.rank_chunks('Znajdź wszystkie dokumenty dotyczące Edyty Drypy i przygotuj zbiorcze podsumowanie informacji o jej wykształceniu, doświadczeniu zawodowym oraz umiejętnościach', [1.,0.], chunks, top_k=5)
        self.assertEqual({i[2].position for i in selected}, set(range(1,7)))

    def test_education_only(self):
        chunks = make_chunks()
        selected = ranking.rank_chunks('Jakie wykształcenie ma Edyta Drypa?', [1.,0.], chunks, top_k=5)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0][2].position, 5)

    def test_comparison(self):
        a=make_chunks(); b=make_chunks(3,'Anna_Kowalska')
        selected=ranking.rank_chunks('Porównaj wykształcenie Edyty Drypy i Anny Kowalskiej',[1.,0.],a+b,top_k=5)
        self.assertEqual({x[2].document_id for x in selected},{2,3})

if __name__ == '__main__': unittest.main()
