import boto3

ddb = boto3.resource('dynamodb', region_name='us-east-1')

print('=== ALL TENANTS ===')
t = ddb.Table('fleetmarshal-tenants-dev')
for item in t.scan().get('Items', []):
    print(f"  {item['tenantId']}  name={item.get('businessName','?')}  tier={item.get('tier')}")

print()
print('=== ALL CONNECTIONS ===')
c = ddb.Table('fleetmarshal-connections-dev')
for item in c.scan().get('Items', []):
    print(f"  {item['id']}  name={item.get('name','?')}  tenant={item.get('tenantId')}  isDemo={item.get('isDemo',False)}")

print()
print('=== ALL USERS ===')
u = ddb.Table('fleetmarshal-users-dev')
for item in u.scan().get('Items', []):
    print(f"  {item['email']}  tenant={item.get('tenantId')}  role={item.get('role')}")
