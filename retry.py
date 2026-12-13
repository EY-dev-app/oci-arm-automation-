import datetime as dt
import os
import sys
import uuid

import oci

SHAPE = "VM.Standard.A1.Flex"
REGION = os.environ["OCI_REGION"]
NAME = os.environ.get("OCI_INSTANCE_NAME", "arm-worker")
TAG = "arm-capacity-helper"
NO_RETRY = oci.retry.NoneRetryStrategy()

def output(value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("result=" + value + "\n")
    else:
        print("result=" + value)

def all_pages(method, *args, **kwargs):
    return oci.pagination.list_call_get_all_results(method, *args, **kwargs).data

def main():
    end = dt.datetime.fromisoformat(os.environ["RETRY_UNTIL_UTC"].replace("Z", "+00:00"))
    if dt.datetime.now(dt.timezone.utc) >= end:
        output("expired")
        return
    config = dict(user=os.environ["OCI_USER"], tenancy=os.environ["OCI_TENANCY"],
                  fingerprint=os.environ["OCI_FINGERPRINT"], region=REGION,
                  key_content=os.environ["OCI_API_PRIVATE_KEY"])
    oci.config.validate_config(config)
    compartment = config["tenancy"]
    pubkey = os.environ["SSH_PUBLIC_KEY"].strip()
    if not pubkey.startswith(("ssh-rsa ", "ssh-ed25519 ", "ecdsa-sha2-")) or "\n" in pubkey:
        raise ValueError("SSH_PUBLIC_KEY must be a single OpenSSH public key.")
    compute = oci.core.ComputeClient(config, retry_strategy=NO_RETRY, timeout=(10, 30))
    network = oci.core.VirtualNetworkClient(config, retry_strategy=NO_RETRY, timeout=(10, 30))
    identity = oci.identity.IdentityClient(config, retry_strategy=NO_RETRY, timeout=(10, 30))
    block = oci.core.BlockstorageClient(config, retry_strategy=NO_RETRY, timeout=(10, 30))
    subscriptions = identity.list_region_subscriptions(compartment).data
    if not any(r.region_name == REGION and r.is_home_region for r in subscriptions):
        raise RuntimeError("Configured region must be the home region.")
    compartments = [compartment] + [c.id for c in all_pages(identity.list_compartments, compartment, compartment_id_in_subtree=True, access_level="ANY") if c.lifecycle_state == "ACTIVE"]
    ads = sorted(a.name for a in identity.list_availability_domains(compartment).data)
    for cid in compartments:
        for inst in all_pages(compute.list_instances, cid):
            if inst.lifecycle_state not in ("TERMINATED", "TERMINATING") and (inst.shape == SHAPE or inst.display_name == NAME or (inst.freeform_tags or {}).get("purpose") == TAG):
                if inst.display_name == NAME or (inst.freeform_tags or {}).get("purpose") == TAG:
                    print("Existing target instance found; no duplicate will be created.")
                    output("success")
                    return
                raise RuntimeError("Another A1 instance exists; stopping to protect the free quota.")
    used = 0
    for cid in compartments:
        for vol in all_pages(block.list_volumes, compartment_id=cid):
            if vol.lifecycle_state not in ("TERMINATED", "TERMINATING"):
                used += int(vol.size_in_gbs)
        for ad in ads:
            for vol in all_pages(block.list_boot_volumes, availability_domain=ad, compartment_id=cid):
                if vol.lifecycle_state not in ("TERMINATED", "TERMINATING"):
                    used += int(vol.size_in_gbs)
    if used + 50 > 200:
        raise RuntimeError("Combined storage could exceed the 200 GB free quota.")
    vcns = [v for v in all_pages(network.list_vcns, compartment) if v.display_name == os.environ["OCI_NETWORK_NAME"] and v.lifecycle_state == "AVAILABLE"]
    if len(vcns) != 1:
        raise RuntimeError("Expected one existing configured network.")
    subnets = [s for s in all_pages(network.list_subnets, compartment, vcn_id=vcns[0].id) if not s.prohibit_public_ip_on_vnic and s.availability_domain is None and s.lifecycle_state == "AVAILABLE"]
    if len(subnets) != 1:
        raise RuntimeError("Expected one regional public subnet.")
    images = [i for i in all_pages(compute.list_images, compartment, shape=SHAPE, operating_system="Canonical Ubuntu") if i.lifecycle_state == "AVAILABLE" and i.base_image_id is None and i.display_name.startswith("Canonical-Ubuntu-24.04") and "aarch64" in i.display_name.lower()]
    if not images:
        raise RuntimeError("No matching Ubuntu 24.04 ARM platform image found.")
    image = max(images, key=lambda i: i.time_created)
    print("Selected image:", image.display_name)
    if os.environ.get("DRY_RUN", "true") != "false":
        print("Dry run passed: 1 OCPU, 6 GB, 50 GB balanced boot volume, existing configured network.")
        output("dry_run")
        return
    for ad in ads:
        if dt.datetime.now(dt.timezone.utc) >= end:
            output("expired")
            return
        details = oci.core.models.LaunchInstanceDetails(
            availability_domain=ad, compartment_id=compartment,
            display_name=NAME, shape=SHAPE,
            shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(ocpus=1, memory_in_gbs=6),
            source_details=oci.core.models.InstanceSourceViaImageDetails(image_id=image.id, boot_volume_size_in_gbs=50, boot_volume_vpus_per_gb=10),
            create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnets[0].id, assign_public_ip=True),
            metadata={"ssh_authorized_keys": pubkey},
            freeform_tags={"purpose": TAG},
            is_pv_encryption_in_transit_enabled=True)
        try:
            response = compute.launch_instance(details, opc_retry_token=str(uuid.uuid4()), retry_strategy=NO_RETRY)
            print("Instance creation accepted:", response.data.lifecycle_state)
            output("success")
            return
        except oci.exceptions.ServiceError as exc:
            if "out of host capacity" in exc.message.lower():
                print(ad, ": out of host capacity")
            elif exc.status == 429:
                raise RuntimeError("Rate limited; stopping future attempts.")
            else:
                raise
    output("retry")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Avoid dumping configuration or credentials into logs.
        if isinstance(exc, oci.exceptions.ServiceError):
            print("OCI error:", exc.status, exc.code)
        else:
            print("Stopped:", type(exc).__name__)
        output("error")
        sys.exit(1)
