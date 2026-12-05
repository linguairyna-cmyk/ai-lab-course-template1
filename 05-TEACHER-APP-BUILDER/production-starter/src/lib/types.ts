export type Role = "student" | "teacher" | "admin";

export interface Course {
  id: string;
  title: string;
  description: string;
}

export interface Lesson {
  id: string;
  course_id: string;
  position: number;
  title: string;
  body: string;
  published: boolean;
}

export type SubmissionStatus = "submitted" | "reviewed";

export interface Submission {
  id: string;
  lesson_id: string;
  student_id: string;
  answer: string;
  status: SubmissionStatus;
  feedback: string | null;
}
