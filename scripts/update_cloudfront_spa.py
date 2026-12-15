import boto3
import os
import sys

DISTRIBUTION_ID = os.environ.get("CLOUDFRONT_DISTRIBUTION_ID", "")

def update_spa_config():
    if not DISTRIBUTION_ID:
        sys.exit("Set CLOUDFRONT_DISTRIBUTION_ID to your CloudFront distribution id.")
    client = boto3.client('cloudfront')
    
    print(f"Fetching config for {DISTRIBUTION_ID}...")
    try:
        response = client.get_distribution_config(Id=DISTRIBUTION_ID)
        config = response['DistributionConfig']
        etag = response['ETag']
        
        # Define the Custom Error Responses needed for SPA
        custom_responses = {
            'Quantity': 2,
            'Items': [
                {
                    'ErrorCode': 403,
                    'ResponsePagePath': '/index.html',
                    'ResponseCode': '200',
                    'ErrorCachingMinTTL': 10
                },
                {
                    'ErrorCode': 404,
                    'ResponsePagePath': '/index.html',
                    'ResponseCode': '200',
                    'ErrorCachingMinTTL': 10
                }
            ]
        }
        
        # Check if already configured to avoid unnecessary updates
        current_responses = config.get('CustomErrorResponses', {'Quantity': 0})
        if current_responses.get('Quantity') == 2:
            print("Custom Error Responses might already be set. Overwriting to ensure correctness.")
            
        config['CustomErrorResponses'] = custom_responses
        
        print("Updating distribution config...")
        client.update_distribution(
            Id=DISTRIBUTION_ID,
            IfMatch=etag,
            DistributionConfig=config
        )
        print("Successfully updated CloudFront for SPA routing.")
        
    except Exception as e:
        print(f"Failed to update distribution: {e}")
        sys.exit(1)

if __name__ == "__main__":
    update_spa_config()
