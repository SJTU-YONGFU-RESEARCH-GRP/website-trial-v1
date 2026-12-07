layout = RBA::Layout::new
layout.read($input)
tops = layout.top_cells.map(&:name)
abort("Expected exactly one top cell #{$expected}; found #{tops.inspect}") unless tops == [$expected]
