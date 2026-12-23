export type ErrorCode =
	| 'network_error'
	| 'timeout'
	| 'aborted'
	| 'NOT_FOUND'
	| 'PROJECT_ACCESS_REQUIRES_PRO'
	| 'FAKE_CODE'
	| (string & {});
