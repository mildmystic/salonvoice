-- Demo data: "Glow Salon", 2 stylists, 3 services, working hours aur lunch break.
-- Dobara chalane par kuch dobara nahi banta (pehle check karta hai).
DO $$
DECLARE
    v_salon BIGINT;
    v_asha BIGINT;
    v_ravi BIGINT;
BEGIN
    -- Salon pehle se hai toh yahin ruk jao.
    IF EXISTS (SELECT 1 FROM salons WHERE name = 'Glow Salon') THEN
        RAISE NOTICE 'Glow Salon already exists, nothing to do';
        RETURN;
    END IF;
    INSERT INTO salons (name) VALUES ('Glow Salon') RETURNING id INTO v_salon;
    INSERT INTO staff (salon_id, name) VALUES (v_salon, 'Asha') RETURNING id INTO v_asha;
    INSERT INTO staff (salon_id, name) VALUES (v_salon, 'Ravi') RETURNING id INTO v_ravi;
    INSERT INTO services (salon_id, name, duration_minutes, price_inr) VALUES
        (v_salon, 'Haircut', 30, 300),
        (v_salon, 'Facial', 60, 900),
        (v_salon, 'Hair spa', 45, 700);
    -- monday se Sunday(0 se 5), subah 10 se shaam 8. sunday close (row hi nahi hai).
    INSERT INTO staff_hours (salon_id, staff_id, weekday, opens, closes)
        SELECT v_salon, st, d, TIME '10:00', TIME '20:00'
        FROM unnest(ARRAY[v_asha, v_ravi]) AS st, generate_series(0, 5) AS d;
    -- Dopahar 1 se 2 ka lunch break, dono stylists ka.
    INSERT INTO staff_breaks (salon_id, staff_id, weekday, starts, ends)
        SELECT v_salon, st, d, TIME '13:00', TIME '14:00'
        FROM unnest(ARRAY[v_asha, v_ravi]) AS st, generate_series(0, 5) AS d;
END $$;
