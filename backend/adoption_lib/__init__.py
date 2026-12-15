"""Shared organization adoption engine.

FleetMarshal Lambda handlers and the standalone orgadopt CLI both import this
package. Analysis stays free of boto3. AWS calls live in awsops.
"""
