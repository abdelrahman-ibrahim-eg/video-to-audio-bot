import unittest
from bot.capabilities.drug_names import review, study_index

class ReviewTest(unittest.TestCase):
    def test_alias_and_negation_preserved(self):
        msg, rows = review('ما تخلطش ميتفورمين مع جلي كلازيد ولا مع Metformin.')
        self.assertEqual(msg, 'ما تخلطش ميتفورمين (Metformin) مع جلي كلازيد (Gliclazide) ولا مع Metformin.')
        self.assertEqual([r['status'] for r in rows], ['reference','reference','already_latin'])

    def test_uncertain_original_survives(self):
        msg, rows = review('بالإنجليزي، الإنجليزي، الإنجليزية، إنجليزي، استخدام مدفور أو أباجليفلوزين.')
        self.assertIn('استخدام مدفور أو أباجليفلوزين [الاسم محتاج مراجعة]', msg)
        self.assertEqual([r['heard'] for r in rows], ['أباجليفلوزين'])
        self.assertIsNone(rows[0]['reference'])

    def test_review_index_does_not_repeat_bad_dose(self):
        s = {'start': 30, 'text': 'الجرعة 5 ملليجرام مع الأكل'}
        text = study_index({'segments':[s]}, [])
        self.assertNotIn('5 ملليجرام',text)
        self.assertIn('00:30', text)
