from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from proxia.classification.heuristics import classify_hosting, classify_mobile
from proxia.models import GeoInfo


@dataclass(frozen=True, slots=True)
class ClassificationRules:
    def apply(
        self,
        geo: GeoInfo,
        *,
        openasn_record: Mapping[str, Any] | None = None,
        merged_record: Mapping[str, Any] | None = None,
    ) -> GeoInfo:
        asn = geo.asn
        isp = geo.isp
        org = geo.org
        mmdb_hosting = False
        mmdb_mobile = False

        if openasn_record is not None:
            if not asn and (raw_asn := openasn_record.get("asn")) is not None:
                asn = f"AS{raw_asn}"
            as_org = str(openasn_record.get("as_org") or "").strip()
            if as_org:
                if not org:
                    org = as_org
                if not isp:
                    isp = as_org
            core_verdict = str(openasn_record.get("core_verdict") or "").lower()
            mmdb_hosting = bool(
                openasn_record.get("datacenter_range")
                or openasn_record.get("vpn_range")
                or openasn_record.get("vpn_provider")
                or openasn_record.get("bad_asn")
                or openasn_record.get("hosting_extra")
                or openasn_record.get("cdn")
                or core_verdict in {"hosting", "vpn", "tor"}
            )
            mmdb_mobile = bool(openasn_record.get("mobile_carrier") or core_verdict == "mobile")

        if merged_record is not None:
            asn_block = merged_record.get("asn")
            if isinstance(asn_block, Mapping):
                if not asn and (raw_asn := asn_block.get("autonomous_system_number")) is not None:
                    asn = f"AS{raw_asn}"
                merged_org = str(asn_block.get("autonomous_system_organization") or "").strip()
                if merged_org:
                    if not org:
                        org = merged_org
                    if not isp:
                        isp = merged_org
            proxy_block = merged_record.get("proxy")
            if isinstance(proxy_block, Mapping):
                mmdb_hosting = mmdb_hosting or bool(
                    proxy_block.get("is_hosting")
                    or proxy_block.get("is_vpn")
                    or proxy_block.get("is_tor")
                    or proxy_block.get("is_cdn")
                )

        hosting = geo.hosting or mmdb_hosting or classify_hosting(isp, org)
        mobile = geo.mobile or mmdb_mobile or classify_mobile(isp, org)
        if asn == geo.asn and isp == geo.isp and org == geo.org and hosting == geo.hosting and mobile == geo.mobile:
            return geo
        return replace(geo, asn=asn, isp=isp, org=org, hosting=hosting, mobile=mobile)
