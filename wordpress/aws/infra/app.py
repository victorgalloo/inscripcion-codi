#!/usr/bin/env python3
import aws_cdk as cdk

from stack import PagaConCodiStack

app = cdk.App()
PagaConCodiStack(app, "PagaConCodi")
app.synth()
