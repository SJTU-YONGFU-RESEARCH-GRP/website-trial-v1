"""Bounded BUF frame correction; real added PG geometry remains PV-pending."""
FRAME_NM=(1890,3400,27090,6100)
PG_EXTENSIONS_NM=((27060,6030,27090,6170),(27060,3330,27090,3470))
def validate_signal_bounds(bounds):
    if len(bounds)!=4 or not (FRAME_NM[0]<=bounds[0]<=bounds[2]<=FRAME_NM[2] and FRAME_NM[1]<=bounds[1]<=bounds[3]<=FRAME_NM[3]):
        raise ValueError('non-PG mapped geometry outside composite body')
