import boto3
import os

dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
table = dynamodb.Table('fleetmarshal-users-dev')

def update_role(email, role):
    try:
        response = table.update_item(
            Key={'email': email},
            UpdateExpression="set #r = :r",
            ExpressionAttributeNames={'#r': 'role'},
            ExpressionAttributeValues={':r': role},
            ReturnValues="UPDATED_NEW"
        )
        print(f"Updated {email} to role {role}")
        print(response)
    except Exception as e:
        print(e)

if __name__ == "__main__":
    update_role('testuser5@example.com', 'ReadOnly')
