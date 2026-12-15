import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError

# Setup Environment variables BEFORE importing scan
os.environ['USERS_TABLE'] = 'mock-users'
os.environ['SCAN_RESULTS_TABLE'] = 'mock-scans'
os.environ['CONNECTIONS_TABLE'] = 'mock-connections'
os.environ['APPROVED_SETTINGS_TABLE'] = 'mock-settings'

# Import the module to test
import scan

class TestControlTowerDetection(unittest.TestCase):
    def test_offline_mode_detection(self):
        # Offline: conn-1 is True
        self.assertTrue(scan.check_control_tower_status(True, {'id': 'conn-1'}))
        # Offline: conn-2 is False
        self.assertFalse(scan.check_control_tower_status(True, {'id': 'conn-2'}))

    @patch('scan.assume_role')
    def test_online_detection_found(self, mock_assume_role):
        # Setup Mocks
        mock_session = MagicMock()
        mock_iam = MagicMock()
        
        mock_assume_role.return_value = mock_session
        mock_session.client.return_value = mock_iam
        
        # Scenario: get_role succeeds
        mock_iam.get_role.return_value = {'Role': {'RoleName': 'AWSControlTowerExecution'}}
        
        conn_info = {'roleArn': 'arn:aws:iam::123:role/Admin', 'externalId': 'ext-1'}
        result = scan.check_control_tower_status(False, conn_info)
        
        self.assertTrue(result)
        mock_iam.get_role.assert_called_with(RoleName='AWSControlTowerExecution')

    @patch('scan.assume_role')
    def test_online_detection_not_found(self, mock_assume_role):
        # Setup Mocks
        mock_session = MagicMock()
        mock_iam = MagicMock()
        
        mock_assume_role.return_value = mock_session
        mock_session.client.return_value = mock_iam
        
        # Scenario: get_role raises NoSuchEntity
        error_response = {'Error': {'Code': 'NoSuchEntity'}}
        mock_iam.get_role.side_effect = ClientError(error_response, 'GetRole')
        
        conn_info = {'roleArn': 'arn:aws:iam::123:role/Admin', 'externalId': 'ext-1'}
        result = scan.check_control_tower_status(False, conn_info)
        
        self.assertFalse(result)

    @patch('scan.assume_role')
    def test_online_detection_other_error(self, mock_assume_role):
         # Setup Mocks
        mock_session = MagicMock()
        mock_iam = MagicMock()
        
        mock_assume_role.return_value = mock_session
        mock_session.client.return_value = mock_iam
        
        # Scenario: get_role raises some other error (e.g. AccessDenied)
        error_response = {'Error': {'Code': 'AccessDenied'}}
        mock_iam.get_role.side_effect = ClientError(error_response, 'GetRole')
        
        conn_info = {'roleArn': 'arn:aws:iam::123:role/Admin', 'externalId': 'ext-1'}
        
        # The function currently catches generic Exception and returns False, printing error
        # Effectively it returns False on error
        result = scan.check_control_tower_status(False, conn_info)
        self.assertFalse(result)

if __name__ == '__main__':
    unittest.main()
