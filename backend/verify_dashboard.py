import os
import json
import unittest
from unittest.mock import MagicMock, patch

# Env vars before import
os.environ['CONNECTIONS_TABLE'] = 'mock-connections'
os.environ['USERS_TABLE'] = 'mock-users' # Added to fix KeyError
os.environ['IS_OFFLINE'] = 'True'

import connections

class TestDashboardAPI(unittest.TestCase):
    def test_get_all_includes_ct_status(self):
        # 1. Setup Mock Data
        mock_data = [
            {'id': 'conn-1', 'name': 'Test CT', 'isControlTower': True, 'tenantId': 't1'},
            {'id': 'conn-2', 'name': 'Test Standard', 'isControlTower': False, 'tenantId': 't1'}
        ]
        
        # 2. Patch load_mock_data to return this
        with patch('connections.load_mock_data', return_value=mock_data):
            response = connections.get_all({}, {})
            
            self.assertEqual(response['statusCode'], 200)
            body = json.loads(response['body'])
            
            # 3. Verify fields
            ct_conn = next(c for c in body if c['id'] == 'conn-1')
            std_conn = next(c for c in body if c['id'] == 'conn-2')
            
            self.assertIn('isControlTower', ct_conn)
            self.assertTrue(ct_conn['isControlTower'])
            
            self.assertIn('isControlTower', std_conn)
            self.assertFalse(std_conn['isControlTower'])
            
            print("Verified: API returns isControlTower field.")

if __name__ == '__main__':
    unittest.main()
