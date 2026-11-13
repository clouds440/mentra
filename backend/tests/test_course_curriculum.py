from copy import deepcopy

from pydantic import ValidationError
import unittest

from app.courses.curriculum import Curriculum


def outline():
    return {
        'title': 'Arabic alphabet',
        'goal': 'Recognize letters in connected words.',
        'modules': [{
            'key': 'alphabet',
            'title': 'Letter forms',
            'sessions': [
                {
                    'key': key,
                    'title': title,
                    'effort_minutes': 20,
                    'objectives': [{'key': 'identify', 'outcome': title}],
                }
                for key, title in (
                    ('isolated', 'Identify isolated letters'),
                    ('medial', 'Identify medial letter forms'),
                    ('joining', 'Explain when joining stops'),
                )
            ],
        }],
        'dependencies': [
            {'prerequisite': 'isolated', 'dependent': 'medial'},
            {'prerequisite': 'isolated', 'dependent': 'joining', 'kind': 'advisory'},
        ],
    }


class CurriculumTests(unittest.TestCase):
    def test_digest_preserves_session_order_and_normalizes_unordered_edges(self):
        data = outline()
        original = Curriculum.model_validate(data)
        data['dependencies'].reverse()
        assert Curriculum.model_validate(data).canonical_digest() == original.canonical_digest()
        data['policy'] = 'nonlinear'
        reordered = deepcopy(data)
        reordered['modules'][0]['sessions'].reverse()
        assert Curriculum.model_validate(data).canonical_digest() != Curriculum.model_validate(reordered).canonical_digest()


    def test_reversed_mandatory_dependency_conflicts_with_linear_order_only(self):
        data = outline()
        data['dependencies'] = [{'prerequisite': 'joining', 'dependent': 'isolated'}]
        with self.assertRaisesRegex(ValidationError, 'progression order'):
            Curriculum.model_validate(data)
        data['policy'] = 'nonlinear'
        Curriculum.model_validate(data)


    def test_advisory_edge_never_blocks_linear_order(self):
        data = outline()
        data['dependencies'].append({'prerequisite': 'joining', 'dependent': 'isolated', 'kind': 'advisory'})
        Curriculum.model_validate(data)


    def test_invalid_edges_are_rejected(self):
        for prerequisite, dependent in [('missing', 'joining'), ('medial', 'medial'), ('isolated', 'medial')]:
            with self.subTest(prerequisite=prerequisite, dependent=dependent):
                data = outline()
                data['dependencies'].append({'prerequisite': prerequisite, 'dependent': dependent})
                with self.assertRaises(ValidationError):
                    Curriculum.model_validate(data)


    def test_assessment_requirement_targets_local_objectives(self):
        data = outline()
        session = data['modules'][0]['sessions'][0]
        session['kind'] = 'assessment_only'
        with self.assertRaisesRegex(ValidationError, 'required assessment'):
            Curriculum.model_validate(data)
        session['assessment'] = {'required': True, 'objective_keys': ['missing']}
        with self.assertRaisesRegex(ValidationError, 'Assessment targets'):
            Curriculum.model_validate(data)
        session['assessment']['objective_keys'] = ['identify']
        data.update(policy='linear_passing', passing_percent=80)
        Curriculum.model_validate(data)


    def test_unsupported_contract_and_source_specific_fields_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'format_version'):
            Curriculum.model_validate(outline() | {'format_version': 2})
        with self.assertRaisesRegex(ValidationError, 'external_course_id'):
            Curriculum.model_validate(outline() | {'external_course_id': 'untrusted'})
