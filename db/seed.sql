INSERT INTO providers VALUES
  ('dr_nair',  'Dr. Priya Nair',  'family medicine'),
  ('dr_hale',  'Dr. Thomas Hale', 'internal medicine');

INSERT INTO insurance_plans VALUES
  ('Blue Cross', TRUE), ('Aetna', TRUE), ('Kaiser', FALSE), ('Medicare', TRUE);

INSERT INTO patients VALUES
  ('pat_dana',   '+14155550101', 'Dana',   'Whitfield', '1988-04-12', 'Blue Cross', 'active'),
  ('pat_marcus', '+14155550102', 'Marcus', 'Lee',       '1975-11-30', 'Aetna',      'active'),
  ('pat_owen',   '+14155550104', 'Owen',   'Castillo',  '1969-02-19', NULL,         'balance_hold');

INSERT INTO slots (slot_id, provider_id, starts_at, duration_min, is_booked)
SELECT
  'slot_' || p.provider_id || '_' || to_char(d, 'YYYYMMDD') || '_' || h,
  p.provider_id,
  (d + make_interval(hours => h))::timestamptz,
  40,
  (d < current_date + 2)
FROM providers p
CROSS JOIN generate_series(current_date + 1, current_date + 14, interval '1 day') AS d
CROSS JOIN unnest(ARRAY[8, 9, 10, 11, 13, 14, 15, 16]) AS h
WHERE extract(dow FROM d) NOT IN (0, 6);

INSERT INTO appointments VALUES
  ('apt_dana_1',   'pat_dana',   (SELECT slot_id FROM slots WHERE provider_id = 'dr_nair' AND NOT is_booked ORDER BY starts_at LIMIT 1 OFFSET 20), 'annual physical', 'booked', now()),
  ('apt_marcus_1', 'pat_marcus', (SELECT slot_id FROM slots WHERE provider_id = 'dr_hale' AND is_booked ORDER BY starts_at LIMIT 1),                 'follow-up',       'booked', now());
UPDATE slots SET is_booked = TRUE WHERE slot_id IN (SELECT slot_id FROM appointments);
