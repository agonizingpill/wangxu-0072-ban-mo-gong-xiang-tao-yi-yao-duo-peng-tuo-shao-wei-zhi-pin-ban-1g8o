CREATE TABLE shelf_heat_history (
    ref text PRIMARY KEY, kiln text NOT NULL, shelf text NOT NULL,
    setpoint_c integer NOT NULL CHECK(setpoint_c BETWEEN 800 AND 1300),
    soak_min integer NOT NULL CHECK(soak_min BETWEEN 5 AND 90),
    load_g integer NOT NULL CHECK(load_g>0),
    measured_c integer NOT NULL CHECK(measured_c BETWEEN 700 AND 1500),
    FOREIGN KEY(kiln,shelf) REFERENCES kiln_shelves(kiln,shelf)
);
CREATE TABLE placement_studies (
    code text PRIMARY KEY, slot text NOT NULL REFERENCES firing_slots(code),
    phase text NOT NULL DEFAULT 'queued' CHECK(phase IN ('queued','scored','permitted'))
);
CREATE TABLE proposed_shelves (
    study text NOT NULL REFERENCES placement_studies(code), shelf text NOT NULL,
    ware text NOT NULL REFERENCES consignments(code), estimated_c double precision,
    training_digest text CHECK(length(training_digest)=64), within_envelope boolean,
    PRIMARY KEY(study,shelf), UNIQUE(study,ware)
);
