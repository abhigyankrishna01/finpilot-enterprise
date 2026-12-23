"""Everything a workflow step may use, wired once at start-up."""

from dataclasses import dataclass

from finpilot.agents.llm import Llm, make_llm
from finpilot.config import Settings
from finpilot.connectors.erp import Erp, RestErp
from finpilot.connectors.http import HttpSystem
from finpilot.controls.policy import Policy, load_policy
from finpilot.db import Database


@dataclass
class Services:
    settings: Settings
    db: Database
    erp: Erp
    policy: Policy
    llm: Llm | None = None


def build_services(settings: Settings) -> Services:
    settings.check()
    db = Database(settings.database_url)
    db.create_all()
    system = HttpSystem(
        "erp", settings.erp_base_url, settings.erp_api_key, settings.erp_timeout_seconds
    )
    return Services(
        settings=settings,
        db=db,
        erp=RestErp(system),
        policy=load_policy(settings.policy_file),
        llm=make_llm(settings),
    )
