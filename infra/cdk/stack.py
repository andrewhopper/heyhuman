"""Hardened HeyHuman stack.

EXPERIMENTAL CODE. Do not use in production.

Context values (cdk.json or -c):
  ttlTopicPrefix   MQTT topic prefix (default "heyhuman")
  budgetUsd        monthly AWS Budgets limit for an alert (default 5)
  alertEmail       email for the budget alert (optional; no budget alert without it)
  oneclick         "true" to synth a portable CloudFormation template: the Lambda code
                   comes from CodeBucket/CodeKey parameters and the alert email is a
                   parameter, so the template deploys from the console with no CDK
"""
# File UUID: 7d3b9e52-1c46-4a8f-b2e7-0f5a6c8d3e91

from __future__ import annotations

from pathlib import Path

from aws_cdk import (
    CfnCondition,
    CfnParameter,
    Fn,
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    Tags,
    aws_budgets as budgets,
    aws_dynamodb as dynamodb,
    aws_iam as iam,
    aws_iot as iot,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
)
from constructs import Construct

LAMBDA_DIR = str(Path(__file__).resolve().parents[2] / "lambda")


class HeyHumanStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs: object) -> None:
        super().__init__(scope, construct_id, **kwargs)
        prefix = str(self.node.try_get_context("topicPrefix") or "heyhuman")
        Tags.of(self).add("project", "heyhuman")
        Tags.of(self).add("experimental", "true")

        table = dynamodb.Table(
            self,
            "Sessions",
            partition_key=dynamodb.Attribute(name="session_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            encryption=dynamodb.TableEncryption.AWS_MANAGED,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # Append-only event log: session#{id} streams written with each state change, and
        # run#{id} streams the agent writes for itself. Projections can be rebuilt from it.
        events = dynamodb.Table(
            self,
            "Events",
            partition_key=dynamodb.Attribute(name="stream_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="seq", type=dynamodb.AttributeType.NUMBER),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            encryption=dynamodb.TableEncryption.AWS_MANAGED,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,
        )

        oneclick = str(self.node.try_get_context("oneclick") or "").lower() == "true"
        if oneclick:
            code_bucket = CfnParameter(self, "CodeBucket", default=str(self.node.try_get_context("codeBucket") or ""),
                                       description="S3 bucket holding the Lambda zip (same region as the stack)")
            code_key = CfnParameter(self, "CodeKey", default=str(self.node.try_get_context("codeKey") or "heyhuman/lambda.zip"),
                                    description="S3 key of the Lambda zip")
            code = lambda_.Code.from_bucket(
                s3.Bucket.from_bucket_name(self, "CodeSource", code_bucket.value_as_string), code_key.value_as_string)
        else:
            code = lambda_.Code.from_asset(LAMBDA_DIR, exclude=["__pycache__", "*.pyc"])
        env = {"TABLE": table.table_name, "EVENTS_TABLE": events.table_name, "TOPIC_PREFIX": prefix}
        topic_arn = f"arn:aws:iot:{self.region}:{self.account}:topic/{prefix}/*"

        # Down channel (spike): the host page subscribes over MQTT-over-WebSocket with a per-session
        # credential. This authorizer checks it against the session record and returns a policy for
        # that session's down topic only (subscribe/receive, no publish).
        iot_arn_prefix = f"arn:aws:iot:{self.region}:{self.account}"
        authorizer_name = f"{prefix}-down"
        authorizer_fn = lambda_.Function(
            self,
            "DownAuthorizerFn",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="down_authorizer.handler",
            code=code,
            memory_size=256,
            timeout=Duration.seconds(5),
            environment={**env, "IOT_ARN_PREFIX": iot_arn_prefix},
            reserved_concurrent_executions=(int(self.node.try_get_context("authorizerConcurrency"))
                                            if self.node.try_get_context("authorizerConcurrency") else None),
            log_group=logs.LogGroup(
                self, "DownAuthorizerLogs", retention=logs.RetentionDays.TWO_WEEKS, removal_policy=RemovalPolicy.DESTROY
            ),
        )
        authorizer_fn.add_to_role_policy(iam.PolicyStatement(actions=["dynamodb:GetItem"], resources=[table.table_arn]))
        authorizer = iot.CfnAuthorizer(
            self,
            "DownAuthorizer",
            authorizer_name=authorizer_name,
            authorizer_function_arn=authorizer_fn.function_arn,
            # The credential is a random 256-bit value checked against a stored hash, so IoT token
            # signing adds nothing to authorization; it would only pre-filter junk before Lambda runs.
            signing_disabled=True,
            status="ACTIVE",
            enable_caching_for_http=False,
        )
        authorizer_fn.add_permission(
            "IotInvoke",
            principal=iam.ServicePrincipal("iot.amazonaws.com"),
            source_arn=authorizer.attr_arn,
        )

        human_fn = lambda_.Function(
            self,
            "HumanFn",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="human_handler.handler",
            code=code,
            memory_size=256,
            timeout=Duration.seconds(10),
            environment={**env, "DOWN_AUTHORIZER": authorizer_name},
            log_group=logs.LogGroup(
                self, "HumanLogs", retention=logs.RetentionDays.TWO_WEEKS, removal_policy=RemovalPolicy.DESTROY
            ),
        )
        human_fn.add_to_role_policy(
            iam.PolicyStatement(actions=["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:PutItem"], resources=[table.table_arn])
        )
        human_fn.add_to_role_policy(
            iam.PolicyStatement(actions=["dynamodb:PutItem", "dynamodb:Query"], resources=[events.table_arn])
        )
        # Publishes the answer (…/response) and page events (…/up).
        human_fn.add_to_role_policy(iam.PolicyStatement(actions=["iot:Publish"], resources=[topic_arn]))
        human_fn.add_to_role_policy(iam.PolicyStatement(actions=["iot:DescribeEndpoint"], resources=["*"]))
        # Public by design: the human opens the link on any device. Answers need the one-time token.
        human_url = human_fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.NONE)

        agent_fn = lambda_.Function(
            self,
            "AgentFn",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="agent_handler.handler",
            code=code,
            memory_size=256,
            timeout=Duration.seconds(10),
            environment={**env, "HUMAN_URL": human_url.url},
            log_group=logs.LogGroup(
                self, "AgentLogs", retention=logs.RetentionDays.TWO_WEEKS, removal_policy=RemovalPolicy.DESTROY
            ),
        )
        agent_fn.add_to_role_policy(
            iam.PolicyStatement(actions=["dynamodb:PutItem", "dynamodb:GetItem"], resources=[table.table_arn])
        )
        agent_fn.add_to_role_policy(
            iam.PolicyStatement(actions=["dynamodb:PutItem", "dynamodb:Query"], resources=[events.table_arn])
        )
        # Publishes agent payloads to …/{session}/down.
        agent_fn.add_to_role_policy(iam.PolicyStatement(actions=["iot:Publish"], resources=[topic_arn]))
        # Only callers with SigV4 credentials and the policy below can create questions or read answers.
        agent_url = agent_fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.AWS_IAM)

        agent_policy = iam.ManagedPolicy(
            self,
            "AgentPolicy",
            description="Attach to the IAM user or role your agent runs as (experimental HeyHuman).",
            statements=[
                iam.PolicyStatement(
                    actions=["lambda:InvokeFunctionUrl"],
                    resources=[agent_fn.function_arn],
                    conditions={"StringEquals": {"lambda:FunctionUrlAuthType": "AWS_IAM"}},
                ),
                iam.PolicyStatement(actions=["iot:DescribeEndpoint"], resources=["*"]),
                iam.PolicyStatement(
                    actions=["iot:Connect"],
                    resources=[f"arn:aws:iot:{self.region}:{self.account}:client/{prefix}-*"],
                ),
                iam.PolicyStatement(
                    actions=["iot:Subscribe"],
                    resources=[f"arn:aws:iot:{self.region}:{self.account}:topicfilter/{prefix}/*"],
                ),
                iam.PolicyStatement(actions=["iot:Receive"], resources=[topic_arn]),
            ],
        )

        budget_usd = float(self.node.try_get_context("budgetUsd") or 5)
        alert_email = self.node.try_get_context("alertEmail")
        condition = None
        if oneclick:
            email_param = CfnParameter(self, "AlertEmail", default="",
                                       description="Email for a monthly budget alert (leave blank for none)")
            alert_email = email_param.value_as_string
            condition = CfnCondition(self, "HasAlertEmail", expression=Fn.condition_not(Fn.condition_equals(alert_email, "")))
        if alert_email:
            budget = budgets.CfnBudget(
                self,
                "Budget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_type="COST",
                    time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=budget_usd, unit="USD"),
                    cost_filters={"TagKeyValue": ["user:project$heyhuman"]},
                ),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(
                            comparison_operator="GREATER_THAN",
                            notification_type="ACTUAL",
                            threshold=80,
                            threshold_type="PERCENTAGE",
                        ),
                        subscribers=[budgets.CfnBudget.SubscriberProperty(address=alert_email, subscription_type="EMAIL")],
                    )
                ],
            )
            if condition is not None:
                budget.cfn_options.condition = condition

        CfnOutput(self, "AgentUrl", value=agent_url.url)
        CfnOutput(self, "HumanUrl", value=human_url.url)
        CfnOutput(self, "AgentPolicyArn", value=agent_policy.managed_policy_arn)
        CfnOutput(self, "TopicPrefix", value=prefix)
        CfnOutput(self, "DownAuthorizerName", value=authorizer_name)
