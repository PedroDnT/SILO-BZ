-- #1541. Run against an isolated, fully installed PostgreSQL test database.
-- A report close mentioned in a title is distinct from both register dates.
BEGIN;
SET LOCAL plpgsql.check_asserts = on;
INSERT INTO public.cia_company(cd_cvm, cnpj_cia, denom_cia)
VALUES ('99541', '99999990000001', 'Synthetic issuer');
INSERT INTO public.cia_event(cd_cvm, cnpj_cia, data_refer, data_entrega,
                             protocolo, versao, categoria, assunto)
VALUES ('99541', '99999990000001', '2026-03-01', '2026-04-06 00:00:00+00',
        'fixture-1541', 1, 'Synthetic trustee', 'Year ended 2025-12-31'),
       ('99541', '99999990000001', '2026-03-02', '2026-04-07 00:00:00+00',
        'fixture-1541', 2, 'Synthetic trustee', 'Year ended 2025-12-31');

DO $test$
DECLARE
    zone text;
    event record;
BEGIN
    FOREACH zone IN ARRAY ARRAY['UTC', 'America/Sao_Paulo', 'Asia/Tokyo'] LOOP
        PERFORM set_config('TimeZone', zone, true);
        SELECT * INTO STRICT event
          FROM api.company_events('99541', '2026-04-07', '2026-04-07', 'Synthetic trustee');
        ASSERT event.delivery_date IS NOT DISTINCT FROM DATE '2026-04-07';
        ASSERT event.reference_date IS NOT DISTINCT FROM DATE '2026-03-02';
        ASSERT event.subject = 'Year ended 2025-12-31' AND event.version = 2;
        ASSERT pg_typeof(event.delivery_date) = 'date'::regtype;
        ASSERT NOT EXISTS (SELECT 1 FROM api.company_events('99541', '2026-04-06', '2026-04-06'));
        ASSERT (SELECT count(*) FROM public.cia_event WHERE protocolo = 'fixture-1541') = 2;
    END LOOP;
END
$test$;
ROLLBACK;
