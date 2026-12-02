#!/usr/bin/env python3
"""App de CDK: un solo stack, «Inscrito». `cdk synth` / `cdk deploy` desde esta carpeta."""

import aws_cdk as cdk

from stack import InscritoStack

app = cdk.App()
InscritoStack(app, "Inscrito")
app.synth()
