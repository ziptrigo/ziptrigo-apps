import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..models import Decision, W9Decision
from ..services import current_tax_year, decision_years, decisions_for, set_decision
from .test_actions import make_vendor

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


@pytest.fixture
def vendor(funded_user):
    return make_vendor(funded_user, 'ACME', vetted=True)


def test_the_years_are_the_current_and_the_four_before(funded_user):
    year = current_tax_year(funded_user)

    assert decision_years(year) == [year, year - 1, year - 2, year - 3, year - 4]


def test_the_year_follows_the_users_own_calendar(funded_user, freeze_now):
    freeze_now(2026, 12, 31, 12, 0)  # still 2026 in UTC, already 2027 in Auckland
    assert current_tax_year(funded_user) == 2026
    funded_user.timezone = 'Pacific/Auckland'
    funded_user.save()

    assert current_tax_year(funded_user) == 2027


class TestSetDecision:
    def test_creates_and_updates_the_row_of_a_year(self, funded_user, vendor):
        year = current_tax_year(funded_user)

        first = set_decision(funded_user, vendor, year, Decision.NEEDED)
        second = set_decision(funded_user, vendor, year, Decision.NOT_NEEDED, 'under the limit')

        assert first is not None and second is not None
        assert first.pk == second.pk
        row = W9Decision.objects.get()
        assert (row.decision, row.note) == ('not_needed', 'under the limit')
        assert row.decided_at is not None

    def test_a_year_is_independent_of_another(self, funded_user, vendor):
        year = current_tax_year(funded_user)

        set_decision(funded_user, vendor, year, Decision.NEEDED)
        set_decision(funded_user, vendor, year - 1, Decision.NOT_NEEDED)

        rows = decisions_for(funded_user, [vendor.pk], [year, year - 1])
        assert rows[(vendor.pk, year)].decision == 'needed'
        assert rows[(vendor.pk, year - 1)].decision == 'not_needed'

    def test_going_back_to_not_decided_removes_the_row(self, funded_user, vendor):
        year = current_tax_year(funded_user)
        set_decision(funded_user, vendor, year, Decision.NEEDED)

        assert set_decision(funded_user, vendor, year, Decision.UNDECIDED) is None

        assert not W9Decision.objects.exists()

    def test_not_decided_with_a_note_keeps_the_note(self, funded_user, vendor):
        year = current_tax_year(funded_user)

        row = set_decision(funded_user, vendor, year, Decision.UNDECIDED, 'ask Sam')

        assert row is not None
        assert row.decided_at is None
        assert row.note == 'ask Sam'

    def test_refusals(self, funded_user, other_user, vendor):
        year = current_tax_year(funded_user)
        theirs = make_vendor(other_user, 'Theirs')

        with pytest.raises(ValidationError, match='Unknown vendor'):
            set_decision(funded_user, theirs, year, Decision.NEEDED)
        with pytest.raises(ValidationError) as bad:
            set_decision(funded_user, vendor, year, 'maybe')
        with pytest.raises(ValidationError) as old:
            set_decision(funded_user, vendor, year - 5, Decision.NEEDED)
        with pytest.raises(ValidationError) as future:
            set_decision(funded_user, vendor, year + 1, Decision.NEEDED)
        with pytest.raises(ValidationError) as long:
            set_decision(funded_user, vendor, year, Decision.NEEDED, 'x' * 501)

        assert 'decision' in bad.value.message_dict
        assert 'tax_year' in old.value.message_dict
        assert 'tax_year' in future.value.message_dict
        assert 'note' in long.value.message_dict
        assert not W9Decision.objects.exists()


def test_decisions_for_is_one_query(funded_user, vendor):
    year = current_tax_year(funded_user)
    other = make_vendor(funded_user, 'Other')
    set_decision(funded_user, vendor, year, Decision.NEEDED)
    set_decision(funded_user, other, year, Decision.NOT_NEEDED)

    with CaptureQueriesContext(connection) as queries:
        rows = decisions_for(funded_user, [vendor.pk, other.pk], decision_years(year))

    assert len(queries) == 1
    assert len(rows) == 2
