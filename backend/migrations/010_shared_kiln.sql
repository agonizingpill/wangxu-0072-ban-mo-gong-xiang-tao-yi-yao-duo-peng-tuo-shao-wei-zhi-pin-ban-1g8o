CREATE TABLE kilns (
    code text PRIMARY KEY, studio text NOT NULL
);
CREATE TABLE kiln_shelves (
    kiln text NOT NULL REFERENCES kilns(code), shelf text NOT NULL,
    max_load_g integer NOT NULL CHECK(max_load_g>0), PRIMARY KEY(kiln,shelf)
);
CREATE TABLE firing_slots (
    code text PRIMARY KEY, kiln text NOT NULL REFERENCES kilns(code),
    lights_at timestamptz NOT NULL, setpoint_c integer NOT NULL CHECK(setpoint_c BETWEEN 800 AND 1300),
    soak_min integer NOT NULL CHECK(soak_min BETWEEN 5 AND 90), ready boolean NOT NULL DEFAULT false,
    UNIQUE(kiln,lights_at)
);
CREATE TABLE consignments (
    code text PRIMARY KEY, potter text NOT NULL,
    glaze text NOT NULL CHECK(glaze IN ('salt','clear','copper')),
    mass_g integer NOT NULL CHECK(mass_g>0),
    pieces integer NOT NULL CHECK(pieces>0),
    low_c integer NOT NULL, high_c integer NOT NULL CHECK(high_c>low_c)
);
CREATE TABLE incompatible_glazes (
    first_glaze text NOT NULL, second_glaze text NOT NULL,
    PRIMARY KEY(first_glaze,second_glaze), CHECK(first_glaze<second_glaze)
);
