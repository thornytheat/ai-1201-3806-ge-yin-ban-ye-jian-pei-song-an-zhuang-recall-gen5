from dataclasses import replace

from quietinstall.panel_neighborhood.service import retrieve


def test_operational_block_removes_candidate_from_every_recall_channel(snapshot, request_args, principal):
    candidates, report = retrieve(snapshot, request_args, principal.groups)
    key = 'crew-001'
    selected = next(candidate for candidate in candidates if candidate.identity==key)
    assert len(selected.channels) >= 2
    suspended = replace(snapshot, masked=frozenset((key,)))
    revised, revised_report = retrieve(suspended, request_args, principal.groups)
    assert key not in {hit.identity for hit in revised}
    assert len(revised) < len(candidates)
    for other in revised:
        assert other.identity != selected.identity
        assert other.channels
