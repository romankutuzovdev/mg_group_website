import sqlite3
import unittest

from tests import test_manager_scope as scope
from app.models.cabinet import DealCreate, DealUpdate, DismantleCellPatch, DismantleMetaPatch


class DismantleCopyTests(unittest.TestCase):
    setUp = scope.ManagerScopeTest.setUp
    tearDown = scope.ManagerScopeTest.tearDown
    auth = scope.ManagerScopeTest.auth

    def car(self, **kw):
        return self.store.create_deal(DealCreate(**{
            'telegram_id': 104, 'title': 'New car', 'vin': 'NEWVIN',
            'lot_number': 'NEWLOT', 'dismantle_yard': 'texas', **kw,
        }))

    def fill(self, deal=None, key='usa_1'):
        deal = deal or self.mine
        self.store.patch_dismantle_cell(deal.id, key, DismantleCellPatch(qty='да', packing='да', note='Сохранить крепления\nУпаковать отдельно'))
        self.store.patch_dismantle_meta(deal.id, DismantleMetaPatch(general_note='Общий комментарий'))
        return deal

    def legacy_uk_car(self):
        deal = self.car(origin_region='uk')
        with self.store._conn() as conn:
            conn.execute('UPDATE deals SET dismantle_template_defaults = 1 WHERE id = ?', (deal.id,))
        return deal

    def sources(self, target, uid=4):
        return self.client.get(f'/api/v1/me/deals/{target.id}/dismantle-map/sources', headers=self.auth(uid))

    def copy(self, target, source=None, uid=4):
        return self.client.post(f'/api/v1/me/deals/{target.id}/dismantle-map/copy', json={'source_deal_id': (source or self.mine).id}, headers=self.auth(uid))

    def test_sources_only_include_compatible_filled_cars_of_this_client(self):
        target = self.car()
        self.fill()
        self.fill(self.other)
        self.car(title='Empty')
        nj = self.car(title='NJ', dismantle_yard='new_jersey')
        self.fill(nj, 'nj_1')
        response = self.sources(target)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([x['deal_id'] for x in response.json()], [self.mine.id])
        self.assertEqual(response.json()[0]['filled_cells'], 1)

    def test_copy_preserves_source_and_new_car_identity_and_produces_draft(self):
        source = self.fill()
        self.store.patch_dismantle_meta(source.id, DismantleMetaPatch(completed=True, yard_code='OLD'))
        before = self.store.get_dismantle_map(source.id).model_dump()
        target = self.car()
        self.store.patch_dismantle_meta(target.id, DismantleMetaPatch(yard_code='NEW'))
        response = self.copy(target)
        self.assertEqual(response.status_code, 200, response.text)
        out = response.json()
        self.assertEqual((out['vin'], out['lot_number'], out['deal_title'], out['yard_code']), ('NEWVIN', 'NEWLOT', 'New car', 'NEW'))
        self.assertEqual(out['general_note'], 'Общий комментарий')
        self.assertEqual((out['cells'][0]['qty'], out['cells'][0]['packing'], out['cells'][0]['note']), ('да', 'да', before['cells'][0]['note']))
        self.assertFalse(out['completed'])
        self.assertIsNone(out['completed_at'])
        self.assertEqual(self.store.get_dismantle_map(source.id).model_dump(), before)
        self.store.patch_dismantle_cell(target.id, 'usa_1', DismantleCellPatch(note='Изменено'))
        self.assertEqual(self.store.get_dismantle_map(source.id).cells[0].note, before['cells'][0]['note'])

    def test_other_client_source_is_forbidden_even_for_admin(self):
        target = self.car()
        self.fill(self.other)
        for uid in (1, 2, 4):
            response = self.copy(target, self.other, uid)
            self.assertEqual(response.status_code, 403, response.text)
        self.assertTrue(all(not c.qty for c in self.store.get_dismantle_map(target.id).cells))

    def test_only_destination_owner_assigned_manager_and_admin_can_copy(self):
        self.fill()
        for uid in (1, 2, 4):
            response = self.copy(self.car(), uid=uid)
            self.assertEqual(response.status_code, 200, response.text)
        for uid in (3, 5, 6):
            target = self.car()
            self.assertEqual(self.sources(target, uid).status_code, 403)
            self.assertEqual(self.copy(target, uid=uid).status_code, 403)

    def test_existing_destination_content_cannot_be_overwritten(self):
        self.fill()
        for field in ('qty', 'packing', 'note', 'general_note'):
            target = self.car()
            if field == 'general_note':
                self.store.patch_dismantle_meta(target.id, DismantleMetaPatch(general_note='Keep'))
            else:
                self.store.patch_dismantle_cell(target.id, 'usa_1', DismantleCellPatch(**{field: '0' if field == 'qty' else 'Keep'}))
            before = self.store.get_dismantle_map(target.id).model_dump()
            for uid in (1, 4):
                self.assertEqual(self.copy(target, uid=uid).status_code, 409)
            self.assertEqual(self.store.get_dismantle_map(target.id).model_dump(), before)

    def test_completed_destination_is_not_reopened(self):
        self.fill()
        target = self.car()
        self.store.patch_dismantle_meta(target.id, DismantleMetaPatch(completed=True))
        for uid in (1, 4):
            self.assertEqual(self.copy(target, uid=uid).status_code, 409)
        self.assertTrue(self.store.get_dismantle_map(target.id).completed)

    def test_second_apply_cannot_replace_the_first_copy(self):
        self.fill()
        second = self.fill(self.car(title='Other source'))
        self.store.patch_dismantle_meta(second.id, DismantleMetaPatch(general_note='Different'))
        target = self.car()
        self.assertEqual(self.copy(target).status_code, 200)
        self.assertEqual(self.copy(target, second).status_code, 409)
        self.assertEqual(self.store.get_dismantle_map(target.id).general_note, 'Общий комментарий')

    def test_variant_and_source_contents_are_rechecked_when_applying(self):
        self.fill()
        target = self.car()
        self.assertEqual(self.sources(target).status_code, 200)
        self.store.update_deal(self.mine.id, DealUpdate(dismantle_yard='new_jersey'))
        self.assertEqual(self.copy(target).status_code, 422)
        for source in (self.car(), self.car(origin_region='uk'), self.car(kind='car', origin_point='port')):
            self.assertEqual(self.copy(target, source).status_code, 422)

    def test_general_comment_only_is_a_usable_source(self):
        self.store.patch_dismantle_meta(self.mine.id, DismantleMetaPatch(general_note='Снять всё'))
        target = self.car()
        self.assertEqual([x['deal_id'] for x in self.sources(target).json()], [self.mine.id])
        response = self.copy(target)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['general_note'], 'Снять всё')

    def test_hidden_rows_from_an_old_form_are_not_templates(self):
        source = self.car(dismantle_yard='new_jersey')
        self.store.patch_dismantle_cell(source.id, 'nj_1', DismantleCellPatch(note='NJ only'))
        self.store.update_deal(source.id, DealUpdate(dismantle_yard='texas'))
        target = self.car()
        self.assertEqual(self.sources(target).json(), [])
        self.assertEqual(self.copy(target, source).status_code, 422)

    def test_missing_source_same_car_invalid_body_and_unauthenticated_requests(self):
        target = self.car()
        self.assertEqual(self.copy(target, target).status_code, 422)
        url = f'/api/v1/me/deals/{target.id}/dismantle-map'
        self.assertEqual(self.client.post(url+'/copy', json={'source_deal_id': 999}, headers=self.auth(4)).status_code, 404)
        for body in ({}, {'source_deal_id': 0}, {'source_deal_id': -1}):
            self.assertEqual(self.client.post(url+'/copy', json=body, headers=self.auth(4)).status_code, 422)
        self.assertEqual(self.client.post(url+'/copy', json={'source_deal_id': self.mine.id}).status_code, 401)
        self.assertEqual(self.client.get(url+'/sources').status_code, 401)

    def test_failed_write_rolls_back_all_copied_rows(self):
        self.fill()
        self.store.patch_dismantle_cell(self.mine.id, 'usa_2', DismantleCellPatch(note='second'))
        target = self.car()
        with self.store._conn() as conn:
            conn.execute("CREATE TRIGGER reject_copy BEFORE INSERT ON deal_dismantle_cells WHEN NEW.deal_id = %d AND NEW.item_key = 'usa_2' BEGIN SELECT RAISE(ABORT, 'failed'); END" % target.id)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.copy_dismantle_map(target.id, self.mine.id, actor=self.store.get_user(4))
        out = self.store.get_dismantle_map(target.id)
        self.assertFalse(any(c.qty or c.packing or c.note for c in out.cells))
        self.assertEqual(out.general_note, '')

    def test_reassigned_manager_cannot_copy_inside_the_transaction(self):
        self.fill()
        target = self.car()
        actor = self.store.get_user(2)
        self.store.assign_client_manager(4, manager_user_id=3, expected_manager_user_id=2)
        with self.assertRaises(PermissionError):
            self.store.copy_dismantle_map(target.id, self.mine.id, actor=actor)

    def test_new_jersey_header_uses_target_specs(self):
        source = self.car(dismantle_yard='new_jersey')
        self.fill(source, 'nj_1')
        target = self.car(title='New Audi', vin='NEWVIN', dismantle_yard='new_jersey', specs={'engine': '2.0L', 'exterior_color': 'Red'})
        response = self.copy(target, source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('NEWVIN', response.json()['header_lines'][0])
        self.assertIn('2.0L', response.json()['header_lines'][1])

    def test_new_uk_map_starts_without_default_quantities(self):
        target = self.car(origin_region='uk')
        out = self.client.get(f'/api/v1/me/deals/{target.id}/dismantle-map', headers=self.auth(4)).json()
        self.assertFalse(any(cell['qty'] or cell['packing'] or cell['note'] for cell in out['cells']))
        self.assertFalse(out['has_saved_content'])

    def test_cleared_uk_default_is_a_source_and_remains_blank_after_copy(self):
        source = self.legacy_uk_car()
        original = self.store.get_dismantle_map(source.id)
        key = next(cell.key for cell in original.cells if cell.qty)
        self.store.patch_dismantle_cell(source.id, key, DismantleCellPatch(qty=''))
        target = self.car(origin_region='uk')
        self.assertEqual([x['deal_id'] for x in self.sources(target).json()], [source.id])
        response = self.copy(target, source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(next(c['qty'] for c in response.json()['cells'] if c['key'] == key), '')
        self.assertTrue(response.json()['has_saved_content'])

    def test_cleared_uk_destination_is_not_overwritten(self):
        source = self.fill(self.car(origin_region='uk'), '1')
        target = self.car(origin_region='uk')
        self.store.patch_dismantle_cell(target.id, '1', DismantleCellPatch(qty=''))
        self.assertEqual(self.copy(target, source).status_code, 409)

    def test_completed_uk_map_with_default_quantities_can_be_a_source(self):
        source = self.legacy_uk_car()
        self.store.patch_dismantle_meta(source.id, DismantleMetaPatch(completed=True))
        target = self.car(origin_region='uk')
        self.assertEqual([x['deal_id'] for x in self.sources(target).json()], [source.id])
        response = self.copy(target, source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['completed'])
        self.assertEqual(response.json()['cells'], [c.model_dump() for c in self.store.get_dismantle_map(source.id).cells])

    def test_new_uk_source_copies_only_explicitly_filled_values(self):
        source = self.car(origin_region='uk')
        self.store.patch_dismantle_cell(source.id, '1', DismantleCellPatch(qty='3'))
        before = self.store.get_dismantle_map(source.id).model_dump()
        target = self.car(origin_region='uk')
        self.assertEqual(self.sources(target).json()[0]['filled_cells'], 1)
        response = self.copy(target, source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['cells'][0]['qty'], '3')
        self.assertFalse(any(c['qty'] or c['packing'] or c['note'] for c in response.json()['cells'][1:]))
        self.assertEqual(self.store.get_dismantle_map(source.id).model_dump(), before)

