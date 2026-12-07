# Opt-in SKY130 reference-parallel LVS policy v1

`reference_parallel_deck.py` derives a new LVS deck and profile from the exact
pinned open-PDK deck and its existing hash-bound profile. It inserts only
`schematic.combine_devices` before the schematic-options block. It does not
edit the pinned source, enable broad `schematic.simplify`, modify GDS or rewrite
the user's reference netlist. The existing backend's exact named-port and pin
correspondence checks remain required. This policy is an experimental opt-in;
existing profiles retain their original behavior.

Run `python3 scripts/acg_cellgen/reference_parallel_deck.py --help` for the five
required source and new output paths. The generated manifest binds the source
and derived decks and profiles by SHA-256. A container profile using `/pdk` must
mount the derived deck read-only at the existing profile's LVS deck path; mount
the derived profile separately. Keep original PDK and source inputs read-only.
The official six-port SKY130 golden reference requires its existing VNB and
`reference_scale: 1e-6` profile, whereas the generated SI-unit reference uses
VSS and `reference_scale: 1`. Do not infer either from the filename.

The finite native regression must cover unchanged INV/NAND2/XOR3 goldens,
strict pin identity and negative asymmetric topology, plus original parallel
MOS references and changed individual gate, body, model, width, and length.
An opt-in deck is not a foundry signoff or proof of correctness for every
circuit. Review and explicitly configure the new profile before production use;
no existing image, global PDK, or profile is changed by this helper.
