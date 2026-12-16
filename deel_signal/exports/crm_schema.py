"""CRM field mappings for contact exports.

Standard fields import as they are. Fields marked custom must exist in the CRM first: create
them once with these API names (HubSpot contact properties; Salesforce Lead fields).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CrmField:
    column: str  # header in the export file: the CRM's property / field API name
    key: str  # key in csv_export.record()
    custom: bool = False


HUBSPOT = [
    CrmField("firstname", "first_name"),
    CrmField("lastname", "last_name"),
    CrmField("email", "work_email"),
    CrmField("phone", "business_phone"),
    CrmField("jobtitle", "title"),
    CrmField("company", "company"),
    CrmField("website", "website"),
    CrmField("country", "country"),
    CrmField("deel_signal_linkedin_url", "linkedin_url", custom=True),
    CrmField("deel_signal_persona", "persona", custom=True),
    CrmField("deel_signal_contact_score", "contact_score", custom=True),
    CrmField("deel_signal_account_score", "account_score", custom=True),
    CrmField("deel_signal_privacy_regime", "region_rule", custom=True),
    CrmField("deel_signal_lawful_basis", "lawful_basis", custom=True),
    CrmField("deel_signal_data_sources", "sources", custom=True),
]

SALESFORCE = [  # Lead object
    CrmField("FirstName", "first_name"),
    CrmField("LastName", "last_name"),
    CrmField("Email", "work_email"),
    CrmField("Phone", "business_phone"),
    CrmField("Title", "title"),
    CrmField("Company", "company"),
    CrmField("Website", "website"),
    CrmField("Country", "country"),
    CrmField("LeadSource", "lead_source"),
    CrmField("LinkedIn_URL__c", "linkedin_url", custom=True),
    CrmField("Persona__c", "persona", custom=True),
    CrmField("Contact_Score__c", "contact_score", custom=True),
    CrmField("Account_Score__c", "account_score", custom=True),
    CrmField("Privacy_Regime__c", "region_rule", custom=True),
    CrmField("Lawful_Basis__c", "lawful_basis", custom=True),
    CrmField("Data_Sources__c", "sources", custom=True),
]

FORMATS: dict[str, list[CrmField] | None] = {"csv": None, "hubspot": HUBSPOT,
                                             "salesforce": SALESFORCE}
