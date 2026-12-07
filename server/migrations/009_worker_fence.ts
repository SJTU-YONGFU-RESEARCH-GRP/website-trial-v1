export const migration009 = {
  version: 9,
  name: "worker_fence_generation",
  sql: `CREATE TABLE worker_fence_generation (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL) STRICT;
        INSERT INTO worker_fence_generation(id,token) VALUES(1,'');`,
} as const;
