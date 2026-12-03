import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from app.models.cabinet import DealCreate, DealUpdate, DismantleCellPatch, DismantleMetaPatch
from app.services.cabinet_store import CabinetStore
from app.services.dismantle_xlsx import build_dismantle_xlsx


class NewUkMapsTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = CabinetStore()
        self.store._path = lambda: root / 'cabinet.db'
        self.store._uploads = lambda: root / 'uploads'
        self.store.init()
        with self.store._conn() as conn:
            conn.execute("INSERT INTO users (telegram_id, created_at) VALUES (1, '2026-01-01')")

    def car(self, **fields):
        return self.store.create_deal(DealCreate(**{
            'telegram_id': 1, 'title': 'New UK car', 'origin_region': 'uk',
            'vin': 'NEWVIN', 'lot_number': 'NEWLOT', **fields,
        }))

    def test_new_car_for_existing_client_starts_empty_and_keeps_part_list(self):
        deal = self.car()
        out = self.store.get_dismantle_map(deal.id)
        self.assertEqual(len(out.cells), 111)
        self.assertEqual(out.cells[0].name, 'Фара в сборе')
        self.assertTrue(all(not (c.qty or c.packing or c.note) for c in out.cells))
        self.assertFalse(out.has_saved_content)
        self.assertFalse(out.completed)
        self.assertEqual((out.vin, out.lot_number), ('NEWVIN', 'NEWLOT'))
        with self.store._conn() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM deal_dismantle_cells').fetchone()[0], 0)
        self.store.init()
        self.assertEqual(self.store.get_dismantle_map(deal.id).model_dump(), out.model_dump())

    def test_first_note_or_packing_save_does_not_restore_default_quantity(self):
        for field in ('note', 'packing'):
            with self.subTest(field=field):
                deal = self.car()
                cell = self.store.patch_dismantle_cell(
                    deal.id, '1', DismantleCellPatch(**{field: 'да'})
                )
                self.assertEqual(cell.qty, '')
                out = self.store.get_dismantle_map(deal.id)
                self.assertEqual(out.cells[0].qty, '')
                self.assertEqual(getattr(out.cells[0], field), 'да')
                self.assertTrue(all(not c.qty for c in out.cells))

    def test_excel_has_part_names_and_empty_user_fields(self):
        out = self.store.get_dismantle_map(self.car().id)
        ws = load_workbook(BytesIO(build_dismantle_xlsx(out))).active
        names = {c.name for c in out.cells}
        rows = [r for r in ws.iter_rows(values_only=True) if r[1] in names]
        self.assertEqual(len(rows), 111)
        self.assertTrue(all(not any(row[2:5]) for row in rows))

    def test_new_car_switched_to_uk_also_starts_empty(self):
        deal = self.car(origin_region='usa')
        self.store.update_deal(deal.id, DealUpdate(origin_region='uk'))
        self.assertTrue(all(not c.qty for c in self.store.get_dismantle_map(deal.id).cells))

    def test_old_schema_migration_preserves_existing_maps_and_rows(self):
        untouched = self.car(title='Old untouched')
        partial = self.car(title='Old partial')
        completed = self.car(title='Old completed')
        self.store.patch_dismantle_cell(partial.id, '1', DismantleCellPatch(qty='7', note='Keep'))
        self.store.patch_dismantle_cell(partial.id, '2', DismantleCellPatch(qty=''))
        self.store.patch_dismantle_meta(completed.id, DismantleMetaPatch(completed=True))
        with self.store._conn() as conn:
            cols = [r[1] for r in conn.execute('PRAGMA table_info(deals)')]
            if 'dismantle_template_defaults' in cols:
                conn.execute('ALTER TABLE deals DROP COLUMN dismantle_template_defaults')
            before = {t: [dict(r) for r in conn.execute(f'SELECT * FROM {t} ORDER BY rowid')]
                      for t in ('users', 'deals', 'deal_dismantle_meta', 'deal_dismantle_cells')}
        self.store.init()
        self.assertEqual(self.store.get_dismantle_map(untouched.id).cells[0].qty, '2')
        out = self.store.get_dismantle_map(partial.id)
        self.assertEqual((out.cells[0].qty, out.cells[0].note, out.cells[1].qty), ('7', 'Keep', ''))
        self.assertEqual(out.cells[2].qty, '1')
        out = self.store.get_dismantle_map(completed.id)
        self.assertTrue(out.completed)
        self.assertEqual(out.cells[0].qty, '2')
        self.store.init()
        with self.store._conn() as conn:
            after = {t: [{k: v for k, v in dict(r).items() if k != 'dismantle_template_defaults'}
                         for r in conn.execute(f'SELECT * FROM {t} ORDER BY rowid')]
                     for t in before}
        self.assertEqual(after, before)
        self.assertTrue(all(not c.qty for c in self.store.get_dismantle_map(self.car().id).cells))

    def test_copy_new_partial_source_keeps_untouched_fields_blank(self):
        source = self.car()
        self.store.patch_dismantle_cell(source.id, '1', DismantleCellPatch(qty='3', note='Copy'))
        target = self.car()
        self.store.copy_dismantle_map(target.id, source.id, actor=self.store.get_user(1))
        out = self.store.get_dismantle_map(target.id)
        self.assertEqual((out.cells[0].qty, out.cells[0].note), ('3', 'Copy'))
        self.assertTrue(all(not (c.qty or c.packing or c.note) for c in out.cells[1:]))
