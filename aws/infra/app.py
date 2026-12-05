#!/usr/bin/env python3
"""App de CDK: un stack, «Inscrito» (la demo). `cdk synth` / `cdk deploy` desde esta carpeta.
Con `-c stack=InscritoReal` sintetiza un servicio aparte con su propio secreto (`inscritoreal/pey`), tabla y
CloudFront, para el cobro real sin apagar el recorrido simulado de la demo (ver aws/modo_real.md)."""

import aws_cdk as cdk

from stack import STACK_PRINCIPAL, InscritoStack

app = cdk.App()
InscritoStack(app, app.node.try_get_context("stack") or STACK_PRINCIPAL)
app.synth()
