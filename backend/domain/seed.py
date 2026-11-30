"""Mock shared kiln, positions and embedded thermocouple cycle histories."""
from itertools import product


def seed(conn):
    conn.execute("INSERT INTO kilns(code,studio) VALUES ('KILN-IX','South Courtyard Shared Kiln') ON CONFLICT DO NOTHING")
    conn.execute(
        "INSERT INTO kiln_shelves(kiln,shelf,max_load_g) VALUES ('KILN-IX','TOP',6000),('KILN-IX','LOW',8000) "
        "ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO firing_slots(code,kiln,lights_at,setpoint_c,soak_min,original_setpoint_c) VALUES "
        "('SHIFT-PM','KILN-IX','2026-12-02 13:45:00+00',1020,20,1020) ON CONFLICT DO NOTHING"
    )
    conn.execute("INSERT INTO incompatible_glazes(first_glaze,second_glaze) VALUES ('clear','salt') ON CONFLICT DO NOTHING")
    for shelf, offset in (("TOP",4),("LOW",-9)):
        for i, (setpoint, soak, grams) in enumerate(product((950,990,1020,1060),(12,20,30),(1500,3200,5500))):
            seen = setpoint + offset + round(.4*(soak-20)) - grams//1600 + (i%3-1)
            conn.execute(
                "INSERT INTO shelf_heat_history(ref,kiln,shelf,setpoint_c,soak_min,load_g,measured_c) "
                "VALUES (%s,'KILN-IX',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (f"H-{shelf}-{i+1:02}",shelf,setpoint,soak,grams,seen),
            )
