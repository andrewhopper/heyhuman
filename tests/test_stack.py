"""Synth the CDK stack and check its security-relevant settings."""
# File UUID: 0c7d4b19-2e85-4a6f-b3c1-9f8e5d2a7b64
import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

from stack import HeyHumanStack


def synth(**ctx: object) -> Template:
    app = cdk.App(context=ctx)
    return Template.from_stack(HeyHumanStack(app, "T", env=cdk.Environment(account="111111111111", region="us-east-1")))


def test_function_urls_iam_for_agent_none_for_human_and_no_cors():
    t = synth()
    urls = t.find_resources("AWS::Lambda::Url")
    assert sorted(u["Properties"]["AuthType"] for u in urls.values()) == ["AWS_IAM", "NONE"]
    assert all("Cors" not in u["Properties"] for u in urls.values())


def test_two_tables_events_keyed_by_stream_and_seq():
    t = synth()
    t.resource_count_is("AWS::DynamoDB::Table", 2)
    t.has_resource_properties("AWS::DynamoDB::Table", {"KeySchema": [{"AttributeName": "stream_id", "KeyType": "HASH"}, {"AttributeName": "seq", "KeyType": "RANGE"}]})


def test_table_ttl_and_encryption():
    synth().has_resource_properties(
        "AWS::DynamoDB::Table",
        {"TimeToLiveSpecification": {"AttributeName": "ttl", "Enabled": True}, "SSESpecification": {"SSEEnabled": True}},
    )


def test_no_wildcard_dynamodb_or_iot_publish():
    policies = synth().find_resources("AWS::IAM::Policy")
    for p in policies.values():
        for st in p["Properties"]["PolicyDocument"]["Statement"]:
            actions = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            assert not any(a.endswith(":*") for a in actions)
            if any(a.startswith("iot:Publish") for a in actions):
                assert "topic/heyhuman/*" in str(st["Resource"])


def test_budget_only_with_email():
    synth().resource_count_is("AWS::Budgets::Budget", 0)
    synth(alertEmail="me@example.com").resource_count_is("AWS::Budgets::Budget", 1)


def test_log_retention_two_weeks():
    synth().all_resources_properties("AWS::Logs::LogGroup", {"RetentionInDays": 14})


def test_oneclick_template_is_portable():
    app = cdk.App(context={"oneclick": "true", "codeBucket": "b"})
    t = Template.from_stack(HeyHumanStack(app, "OC", synthesizer=cdk.BootstraplessSynthesizer()))
    j = t.to_json()
    assert {"CodeBucket", "CodeKey", "AlertEmail"} <= set(j["Parameters"])
    assert "HasAlertEmail" in j["Conditions"]
    for fn in t.find_resources("AWS::Lambda::Function").values():
        assert fn["Properties"]["Code"] == {"S3Bucket": {"Ref": "CodeBucket"}, "S3Key": {"Ref": "CodeKey"}}
    budget = next(iter(t.find_resources("AWS::Budgets::Budget").values()))
    assert budget["Condition"] == "HasAlertEmail"


def test_down_authorizer_is_active_and_only_iot_can_invoke_it():
    t = synth()
    t.has_resource_properties("AWS::IoT::Authorizer", {"AuthorizerName": "heyhuman-down", "Status": "ACTIVE", "SigningDisabled": True})
    t.has_resource_properties("AWS::Lambda::Permission", {"Principal": "iot.amazonaws.com", "Action": "lambda:InvokeFunction",
                                                         "SourceArn": Match.object_like({"Fn::GetAtt": Match.array_with(["Arn"])})})
    fns = t.find_resources("AWS::Lambda::Function")
    human = next(f for f in fns.values() if f["Properties"]["Handler"] == "human_handler.handler")
    assert human["Properties"]["Environment"]["Variables"]["DOWN_AUTHORIZER"] == "heyhuman-down"


def test_down_authorizer_role_reads_one_table_and_cannot_publish():
    t = synth()
    fns = t.find_resources("AWS::Lambda::Function")
    auth_role = next(f for f in fns.values() if f["Properties"]["Handler"] == "down_authorizer.handler")["Properties"]["Role"]["Fn::GetAtt"][0]
    for p in t.find_resources("AWS::IAM::Policy").values():
        if {"Ref": auth_role} in p["Properties"]["Roles"]:
            actions = [a for st in p["Properties"]["PolicyDocument"]["Statement"] for a in (st["Action"] if isinstance(st["Action"], list) else [st["Action"]])]
            assert actions == ["dynamodb:GetItem"]
